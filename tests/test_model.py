import unittest
import tempfile
from pathlib import Path
import joblib
from xgboost import XGBClassifier
import numpy as np
from f1_predictor.model import feature_frame, fit, probabilities, evaluate, FEATURES


def records():
    rows=[]
    for race in range(1,7):
        for driver in range(4):
            rows.append(dict(season=2025,round=race,race_date=f"2025-0{race}-01",start_at=None,
                             circuit_ref="test",driver_ref=f"driver{driver}",team_ref=f"team{driver//2}",
                             dob="2000-01-01",qualifying_position=driver+1,finish_order=driver+1))
    return rows


class ModelTests(unittest.TestCase):
    def test_current_outcomes_cannot_change_current_features(self):
        original=records()
        changed=[dict(row,finish_order=4-row["finish_order"]+1) if row["round"]==3 else row for row in original]
        first,second=feature_frame(original),feature_frame(changed)
        np.testing.assert_equal(first[first["round"]==3][FEATURES].to_numpy(),second[second["round"]==3][FEATURES].to_numpy())
        self.assertNotEqual(first[first["round"]==4].driver_form.tolist(),second[second["round"]==4].driver_form.tolist())

    def test_team_form_updates_once_per_race_and_window_is_three(self):
        frame=feature_frame(records())
        self.assertTrue((frame[frame["round"]==1].team_form==0).all())
        self.assertEqual(frame[(frame["round"]==2)&(frame.driver_ref=="driver0")].team_form.iloc[0],43)
        self.assertEqual(frame[(frame["round"]==6)&(frame.driver_ref=="driver0")].driver_form.iloc[0],75)

    def test_probabilities_and_unknown_categories(self):
        frame=feature_frame(records())
        prep,model=fit(frame)
        unseen=frame.copy()
        unseen["team_ref"]="new_team"
        unseen["circuit_ref"]="new_track"
        unseen["driver_age"]=np.nan
        unseen["qualifying_position"]=np.nan
        predicted=probabilities(prep,model,unseen,1.3)
        np.testing.assert_allclose(predicted.sum(axis=1),1,atol=1e-6)
        self.assertTrue((predicted[:,0] <= predicted[:,:3].sum(axis=1)).all())
        self.assertTrue(np.isfinite(predicted).all())
        self.assertEqual(evaluate(frame,predicted)["races"],6)

    def test_saved_native_model_and_preprocessor_preserve_probabilities(self):
        frame=feature_frame(records())
        prep,model=fit(frame)
        expected=probabilities(prep,model,frame,1.2)
        with tempfile.TemporaryDirectory() as directory:
            folder=Path(directory)
            joblib.dump(prep,folder/"preprocessor.joblib")
            model.save_model(folder/"model.ubj")
            loaded=XGBClassifier()
            loaded.load_model(folder/"model.ubj")
            actual=probabilities(joblib.load(folder/"preprocessor.joblib"),loaded,frame,1.2)
        np.testing.assert_allclose(actual,expected,atol=1e-7)

    def test_future_rows_do_not_change_past_features(self):
        small=feature_frame(records()[:12])
        full=feature_frame(records())
        np.testing.assert_equal(small[FEATURES].to_numpy(),full.iloc[:12][FEATURES].to_numpy())

if __name__=="__main__": unittest.main()
