import csv
from datetime import UTC, date, datetime
from pathlib import Path

from f1_predictor.domain import Circuit, Driver, Qualifying, Race, Result, Team

NOW = datetime(2025, 3, 20, 12, tzinfo=UTC)
CIRCUIT = Circuit("albert_park", "Albert Park", "Australia")
TEAM = Team("mclaren", "McLaren")
DRIVERS = [Driver(ref, name, date(2000, 1, 1), code) for ref, name, code in [
    ("hamilton", "Lewis Hamilton", "HAM"), ("norris", "Lando Norris", "NOR"),
    ("piastri", "Oscar Piastri", "PIA"), ("rookie", "New Driver", "NEW"),
]]
RACE = Race(2025, 1, "Australian Grand Prix", CIRCUIT, date(2025, 3, 16),
            datetime(2025, 3, 16, 4, tzinfo=UTC), datetime(2025, 3, 15, 5, tzinfo=UTC))
FUTURE_RACE = Race(2025, 2, "Next Grand Prix", CIRCUIT, date(2025, 3, 30),
                   datetime(2025, 3, 30, 4, tzinfo=UTC), datetime(2025, 3, 29, 5, tzinfo=UTC))
QUALIFYING = [Qualifying(driver, TEAM, index) for index, driver in enumerate(DRIVERS[:3], 1)]
RESULTS = [Result(driver, TEAM, index, index if index < 4 else 0,
                  [25, 18, 15, 0][index - 1], "Finished" if index < 4 else "Engine")
           for index, driver in enumerate(DRIVERS, 1)]


def write_csv_fixture(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    tables = {
        "drivers": (["driverId", "driverRef", "forename", "surname", "dob", "code"],
                    [[index, d.ref, d.name.split()[0], " ".join(d.name.split()[1:]),
                      d.dob.isoformat(), d.code] for index, d in enumerate(DRIVERS, 1)]),
        "constructors": (["constructorId", "constructorRef", "name"], [[7, "mclaren", "McLaren"]]),
        "circuits": (["circuitId", "circuitRef", "name", "country"],
                     [[1, "albert_park", "Albert Park", "Australia"]]),
        "status": (["statusId", "status"], [[1, "Finished"], [5, "Engine"]]),
        "races": (["raceId", "year", "round", "circuitId", "name", "date", "time", "quali_date", "quali_time"],
                  [[100, 2025, 1, 1, RACE.name, "2025-03-16", "04:00:00", "2025-03-15", "05:00:00"],
                   [101, 2025, 2, 1, FUTURE_RACE.name, "2025-03-30", "04:00:00", "2025-03-29", "05:00:00"],
                   [99, 1994, 1, 1, "Old Grand Prix", "1994-03-01", "\\N", "\\N", "\\N"]]),
        "qualifying": (["raceId", "driverId", "constructorId", "position"],
                       [[100, index, 7, index] for index in range(1, 4)]),
        "results": (["raceId", "driverId", "constructorId", "positionOrder", "grid", "points", "statusId"],
                    [[100, index, 7, index, r.grid, r.points, 1 if index < 4 else 5]
                     for index, r in enumerate(RESULTS, 1)]),
    }
    for name, (header, rows) in tables.items():
        with (directory / f"{name}.csv").open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(header)
            writer.writerows(rows)


class FakeProvider:
    def __init__(self):
        self.schedule_rows = [RACE, FUTURE_RACE]
        self.qualifying_rows = QUALIFYING
        self.result_rows = RESULTS
        self.calls = []
        self.error = None

    def schedule(self, season):
        self.calls.append(("schedule", season))
        if self.error:
            raise self.error
        return [race for race in self.schedule_rows if race.season == season]

    def qualifying(self, season, round_number):
        self.calls.append(("qualifying", season, round_number))
        return self.qualifying_rows if round_number == 1 else []

    def results(self, season, round_number):
        self.calls.append(("results", season, round_number))
        return self.result_rows if round_number == 1 else []
