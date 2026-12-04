import unittest
from pathlib import Path

from f1_predictor.domain import DataValidationError
from f1_predictor.provider import FastF1Provider, ProviderError, ProviderRateLimited


def driver_row(ref="norris", position="1"):
    return {"Driver": {"driverId": ref, "givenName": "Lando", "familyName": "Norris",
                       "dateOfBirth": "1999-11-13", "code": "NOR"},
            "Constructor": {"constructorId": "mclaren", "name": "McLaren"},
            "position": position, "grid": "0", "points": "25", "status": "Finished"}


def schedule_row():
    return {"season": "2025", "round": "1", "raceName": "Australian Grand Prix",
            "Circuit": {"circuitId": "albert_park", "circuitName": "Albert Park",
                        "Location": {"country": "Australia"}},
            "date": "2025-03-16", "time": "04:00:00Z",
            "FirstPractice": {"date": "2025-03-14", "time": "01:30:00Z"},
            "SprintQualifying": {"date": "2025-03-14", "time": "06:00:00Z"},
            "Qualifying": {"date": "2025-03-15", "time": "05:00:00Z"}}


class Response(list):
    def __init__(self, rows, total):
        super().__init__(rows)
        self.total_results = total


class ProviderTests(unittest.TestCase):
    def adapter(self, client, sleeper=lambda _: None):
        return FastF1Provider(Path("unused-cache"), client=client, sleeper=sleeper)

    def test_schedule_uses_main_qualifying_and_utc_times(self):
        class Client:
            def get_race_schedule(self, **kwargs):
                return Response([schedule_row()], 1)

        race = self.adapter(Client()).schedule(2025)[0]
        self.assertEqual(race.qualifying_at.isoformat(), "2025-03-15T05:00:00+00:00")
        self.assertEqual(race.circuit.ref, "albert_park")
        self.assertEqual(race.weekend_start_at.isoformat(), "2025-03-14T01:30:00+00:00")

    def test_pagination_uses_actual_record_count_with_server_capped_pages(self):
        class Client:
            offsets = []

            def get_race_results(self, **kwargs):
                self.offsets.append(kwargs["offset"])
                rows = [driver_row(f"driver_{i}", str(i + 1)) for i in range(4)]
                page = rows[kwargs["offset"]:kwargs["offset"] + 2]
                return Response([{**schedule_row(), "Results": page}], 4)

        client = Client()
        results = self.adapter(client).results(2025, 1)
        self.assertEqual(len(results), 4)
        self.assertEqual(client.offsets, [0, 2])
        self.assertEqual(results[0].grid, 0)

    def test_truncated_response_is_rejected(self):
        class Client:
            def get_race_results(self, **kwargs):
                return Response([], 20)

        with self.assertRaisesRegex(ProviderError, "truncated"):
            self.adapter(Client()).results(2025, 1)

    def test_inconsistent_pagination_totals_are_rejected(self):
        class Client:
            def get_race_results(self, **kwargs):
                return Response([{**schedule_row(), "Results": [driver_row()]}], 0)

        with self.assertRaisesRegex(ProviderError, "inconsistent"):
            self.adapter(Client()).results(2025, 1)

    def test_transient_failures_retry_with_bounded_backoff(self):
        class Client:
            calls = 0

            def get_race_schedule(self, **kwargs):
                self.calls += 1
                if self.calls < 3:
                    raise OSError("temporarily offline")
                return Response([schedule_row()], 1)

        sleeps = []
        client = Client()
        self.assertEqual(len(self.adapter(client, sleeps.append).schedule(2025)), 1)
        self.assertEqual(sleeps, [1, 2])
        self.assertEqual(client.calls, 3)

    def test_rate_limits_are_not_retried(self):
        class Client:
            calls = 0

            def get_race_schedule(self, **kwargs):
                self.calls += 1
                raise ProviderRateLimited("quota reached")

        client = Client()
        sleeps = []
        with self.assertRaises(ProviderRateLimited):
            self.adapter(client, sleeps.append).schedule(2025)
        self.assertEqual(client.calls, 1)
        self.assertEqual(sleeps, [])

    def test_fastf1_wrapped_throttling_message_stops_without_http_status(self):
        # Observed during the real 2026 backfill: ErgastInvalidRequestError
        # preserves the response text but does not attach response.status_code.
        class Client:
            calls = 0

            def get_race_schedule(self, **kwargs):
                self.calls += 1
                raise RuntimeError("Invalid request to Ergast; Server response: 'Too Many Requests'")

        client = Client()
        sleeps = []
        with self.assertRaises(ProviderRateLimited):
            self.adapter(client, sleeps.append).schedule(2025)
        self.assertEqual(client.calls, 1)
        self.assertEqual(sleeps, [])

    def test_wrong_race_and_duplicate_race_are_rejected(self):
        class Client:
            def get_race_results(self, **kwargs):
                return Response([{**schedule_row(), "round": "2", "Results": [driver_row()]}], 1)

            def get_race_schedule(self, **kwargs):
                return Response([schedule_row(), schedule_row()], 2)

        with self.assertRaises(DataValidationError):
            self.adapter(Client()).results(2025, 1)
        with self.assertRaises(DataValidationError):
            self.adapter(Client()).schedule(2025)

    def test_unknown_dob_code_and_unclassified_position_are_preserved(self):
        class Client:
            def get_qualifying_results(self, **kwargs):
                row = driver_row(position="0")
                row["Driver"].pop("dateOfBirth")
                row["Driver"].pop("code")
                return Response([{**schedule_row(), "QualifyingResults": [row]}], 1)

        qualifying = self.adapter(Client()).qualifying(2025, 1)[0]
        self.assertIsNone(qualifying.position)
        self.assertIsNone(qualifying.driver.dob)
        self.assertIsNone(qualifying.driver.code)


if __name__ == "__main__":
    unittest.main()
