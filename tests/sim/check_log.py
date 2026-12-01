"""Checks the log of the simulation scenario of sim.yaml."""

from pathlib import Path
import re
import sys

ANSI = re.compile(r"\x1b\[[0-9;]*m")


def main(path: str) -> int:
    with Path(path).open(encoding="utf-8", errors="replace") as file:
        lines = [ANSI.sub("", line.rstrip()) for line in file]

    failures = []

    def check(condition: bool, message: str) -> None:
        print(("ok   " if condition else "FAIL ") + message)
        if not condition:
            failures.append(message)

    # the expected events, in this order
    expected = [
        "SCENARIO: default consumption limit 5000Wh",
        "Consumption limit: 5000Wh",
        "SCENARIO: EV connects",
        "Enter B1 state",
        "Start session",
        "SCENARIO: authorize",
        "Authorized",
        "Enter B2 state",
        "Set pilot PWM 32.0A, duty 53.33%",
        "SCENARIO: EV requests charging",
        "Enter C2 state",
        "Set AC relay ON",
        "SCENARIO: charging current 10A",
        "Set pilot PWM 10.0A, duty 16.67%",
        "SCENARIO: consumption limit 20000Wh for this session",
        "Consumption limit: 20000Wh",
        "SCENARIO: disable charging",
        "Enter C1 state",
        "Set pilot level +12V",
        "Force switch off ac relay",
        "Set AC relay OFF",
        "SCENARIO: enable charging",
        "Enter C2 state",
        "Set AC relay ON",
        "SCENARIO: EV stops charging",
        "Enter B2 state",
        "Set AC relay OFF",
        "SCENARIO: EV disconnects",
        "Enter A state",
        "Stop session",
        "Consumption limit: 5000Wh",
        "SCENARIO: temperature high",
        "Enter E state",
        "Set pilot level -12V",
        "LED error ON",
        "SCENARIO: temperature normal",
        "Enter A state",
        "LED error off",
        "SCENARIO: pilot short circuit",
        "Enter E state",
        "SCENARIO: clear error, the fault is still present",
        "Clear error",
        "Enter A state",
        "Enter E state",
        "SCENARIO: fault removed",
        "SCENARIO: clear error",
        "Clear error",
        "Enter A state",
        "LED error off",
        "SCENARIO: EV switches between B and C quickly",
        "Enter B1 state",
        "Enter B2 state",
        *(
            ["Enter C2 state", "Set AC relay ON", "Enter B2 state", "Set AC relay OFF"]
            * 5
        ),
        "Relay switched on 5 times within 60s",
        "Enter E state",
        "LED error ON",
        "SCENARIO: clear the relay cycling error",
        "Clear error",
        "Enter A state",
        "LED error off",
        "SCENARIO: END",
    ]
    position = 0
    for event in expected:
        index = next(
            (i for i in range(position, len(lines)) if event in lines[i]), None
        )
        check(index is not None, f"event in order: {event}")
        if index is None:
            break
        position = index + 1

    # recovered by the clear error button, without the 1 min auto clear
    last_clear = max(
        (i for i, line in enumerate(lines) if "SCENARIO: clear error" in line),
        default=len(lines),
    )
    end = next(
        (i for i in range(last_clear + 1, len(lines)) if "SCENARIO: " in lines[i]),
        len(lines),
    )
    check(
        not any("Enter E state" in line for line in lines[last_clear:end]),
        "stays in state A after the error is cleared",
    )

    # no unexpected state changes before the first connect
    first_connect = next(
        (i for i, line in enumerate(lines) if "SCENARIO: EV connects" in line), 0
    )
    check(
        not any(
            "Enter " in line and " state" in line for line in lines[:first_connect]
        ),
        "stays in state A until the vehicle connects",
    )

    # the limit is set by its default, changed for the session and back to the default after
    # the session; it does not change when the session starts or on errors without a session
    first_scenario = next(
        (i for i, line in enumerate(lines) if "SCENARIO: " in line), len(lines)
    )
    limits = [
        m.group(1)
        for line in lines[first_scenario:]
        if (m := re.search(r"Consumption limit: (\d+)Wh", line))
    ]
    check(
        limits == ["5000", "20000", "5000"],
        f"consumption limit 5000, 20000, 5000Wh (got {', '.join(limits)})",
    )

    # relay switched only in C2 (and off by the force switch off / B2 / A)
    cycling = next(
        (i for i, line in enumerate(lines) if "SCENARIO: EV switches" in line),
        len(lines),
    )
    relay_on = [
        i for i, line in enumerate(lines[:cycling]) if "Set AC relay ON" in line
    ]
    check(len(relay_on) == 2, f"relay switched on twice (got {len(relay_on)})")

    # the EV switches between B and C 6 times: the relay switches on 5 times, then the
    # relay cycling error stops it
    cycling_end = next(
        (
            i
            for i in range(cycling, len(lines))
            if "SCENARIO: clear the relay" in lines[i]
        ),
        len(lines),
    )
    relay_on = [
        line for line in lines[cycling:cycling_end] if "Set AC relay ON" in line
    ]
    check(
        len(relay_on) == 5,
        f"relay switched on 5 times by the quickly switching EV (got {len(relay_on)})",
    )

    # session statistics: 6s at 32A and 10s at 10A on 3 x 230V
    match = next(
        (
            re.search(
                r"Stop session, energy (\d+)Wh, session time (\d+)s, charging time (\d+)s",
                line,
            )
            for line in lines
            if "Stop session" in line
        ),
        None,
    )
    check(match is not None, "session statistics logged")
    if match:
        energy, session_time, charging_time = (int(v) for v in match.groups())
        expected_energy = (22080 * 6 + 6900 * 10) / 3600  # 56Wh
        check(
            abs(energy - expected_energy) <= 4,
            f"session energy {energy}Wh ~ {expected_energy:.0f}Wh",
        )
        check(29 <= session_time <= 31, f"session time {session_time}s ~ 30s")
        check(15 <= charging_time <= 17, f"charging time {charging_time}s ~ 16s")

    powers = [
        float(m.group(1))
        for line in lines
        if (m := re.search(r"power (\d+)W", line)) and "evse_energy_meter" in line
    ]
    check(any(abs(p - 22080) < 100 for p in powers), "measured 22080W at 32A")
    check(any(abs(p - 6900) < 50 for p in powers), "measured 6900W at 10A")

    errors = [line for line in lines if "[E]" in line]
    check(not errors, "no errors" + (f": {errors[:3]}" if errors else ""))

    # informational only: on the host delayMicroseconds() is a nanosleep with ~60us
    # granularity, so timing is not representative of the ESP32
    for line in lines:
        if "took a long time" in line:
            print(f"info {line}")

    print(f"\n{len(failures)} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
