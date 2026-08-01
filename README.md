# 🏎️ Formula 1 Podium Predictor

![Python](https://img.shields.io/badge/Python-3.8+-blue.svg)
![Scikit-Learn](https://img.shields.io/badge/Scikit--Learn-Machine_Learning-orange.svg)
![XGBoost](https://img.shields.io/badge/XGBoost-Gradient_Boosting-green.svg)
![Pandas](https://img.shields.io/badge/Pandas-Data_Wrangling-150458.svg)

## 📌 Project Overview
This machine learning project predicts the probability of a Formula 1 driver finishing on the podium (Top 3) in a given race. This project aims to cut through the noise by building a robust classification engine that balances the capabilities of the car, the starting track position, and the driver's current momentum.

**Key Challenge:** F1 podiums represent a massive class imbalance (only 3 drivers out of ~20 get a podium per race). Furthermore, predicting sports requires strict temporal validation to prevent data leakage from future events.

## 📦 Tech Stack & Libraries
This project was built using Python and relies on the following core libraries:
* **Data Manipulation:** `pandas`, `numpy`
* **Machine Learning:** `scikit-learn` (Logistic Regression, GridSearchCV, Metrics, Gradient Boosting Classifier)
* **Data Visualization:** `matplotlib`
* **Model Serialization:** `joblib`

## 🛠️ Installation & Setup
To run the notebooks or use the trained model locally, ensure you have Python 3.8+ installed, then install the required dependencies:

```bash
pip install pandas numpy scikit-learn xgboost matplotlib joblib
```


## ⚙️ Methodology & Feature Engineering
To ensure a robust, "leak-proof" model, the dataset was rigorously engineered:
* **Strict Temporal Split:** Models were trained purely on historical data (pre-2022) and tested on an unseen "modern era" (2022 onwards) to simulate real-world  conditions.
* **Momentum Metric:** Engineered a custom `driver_recent_form` feature to mathematically capture a driver's recent point-scoring trajectory without leaking the current race's outcome.
* **Leakage Eradication:** Dropped all outcome-revealing variables (e.g., `statusId`, fast lap times) prior to training.
* **Categorical Handling:** Leveraged XGBoost's native categorical support (`enable_categorical=True`) for `constructorId` and `circuitId`, bypassing the sparsity issues of One-Hot Encoding.

### Core Features Used:
1. `actual_starting_grid`: The driver's starting position after penalties.
2. `constructorId`: The vehicle/team (Categorical).
3. `circuitId`: The track characteristics (Categorical).
4. `driver_recent_form`: Engineered momentum score.
5. `driver_age`: Driver experience/age at the time of the race.

## 🚀 Modeling Approach

### 1. A/B Testing the Baseline (Logistic Regression)
Before deploying complex algorithms, two Logistic Regression baselines were A/B tested to mathematically prove the necessity of categorical IDs:
* **Model A (Parsimonious):** Only numerical features.
* **Model B (Contextual):** Included One-Hot Encoded track and team IDs.
* *Result:* Model B significantly outperformed Model A, proving F1 is inherently tied to constructor engineering and track characteristics.

### 2. The Advanced Engine (XGBoost)
A Gradient Boosting Classifier (XGBoost) was selected to capture the non-linear realities of racing. 
* **Hyperparameter Tuning:** Exhaustive `GridSearchCV` optimization across `max_depth`, `learning_rate`, `n_estimators`, and sub-sampling parameters.
* **Threshold Fine-Tuning:** Shifted the decision threshold away from the default 50% to maximize **Precision**. In sports analytics, False Positives (predicting a podium that doesn't happen) are much more costly than False Negatives.

## 📊 Results & Evaluation
The hyperparameter-tuned XGBoost model achieved exceptional predictive performance on the unseen 2022+ test set:

* **ROC-AUC Score:** `0.9306` (Exceptional class separation)
* **Precision (Class 1):** `0.68` 
* **Recall (Class 1):** `0.62`
* **Overall Accuracy:** `0.90`

*Conclusion:* The model correctly identifies the majority of podium finishers while maintaining a high precision rate, making it a highly viable tool for race-day strategy. Feature importance analysis confirmed that `actual_starting_grid` and `constructorId` are the dominant predictive factors, validating the hypothesis that track position and hardware dictate modern F1.

## 📁 Repository Structure
* `Data_wrangling.ipynb`: Merged different datsets and data Cleaning.
* `f1_feature_engg_EDA.ipynb`: Creation of `driver_recent_form` and target variables , and finally EDA.
* `f1_baseline_model.ipynb`: Baseline model A/B testing (Logistic Regression).
, XGBoost training, GridSearchCV, and evaluation.
* `f1_advanced_model.ipynb`: XGBoost training, GridSearchCV, and evaluation.

* `f1_podium_xgb_tuned.joblib`: The fully trained, serialized model ready for deployment.

## 🛠️ How to Use (Inference)
You can easily load the pre-trained model to run your own predictions:

```python
import joblib
import pandas as pd

import joblib
import pandas as pd

# 1. Load the pre-trained model
model = joblib.load('f1_podium_xgb_tuned.joblib')

# 2. Create a test driver profile 
# Note: Ensure the DataFrame columns match the training features exactly
test_driver = pd.DataFrame({
    'actual_starting_grid': [3],
    'driver_recent_form': [0.85],
    'driver_age': [25],
    'circuitId': [1],
    'constructorId': [4]
})

# Cast IDs to categories just like in training
test_driver['circuitId'] = test_driver['circuitId'].astype('category')
test_driver['constructorId'] = test_driver['constructorId'].astype('category')

# 3. Predict the probability of a podium finish
probability = model.predict_proba(test_driver)[:, 1]
print(f"Podium Probability: {probability[0]*100:.2f}%")


```

## 🔮 Future Improvements & Scope
To further enhance the predictive power of this classifier and adapt it to real-world race weekend dynamics, the following improvements are planned:

* **Integration of Live Practice/Qualifying Pace:** Incorporating practice session lap deltas or qualifying gap-to-pole metrics via the `FastF1` API to gauge track-specific weekend form before the race starts.
* **Weather & Track Condition Interaction:** Introducing weather variables (e.g., probability of precipitation, track temperature), as wet or mixed-condition races significantly increase midfield podium opportunities and reduce the predictive weight of raw car pace.