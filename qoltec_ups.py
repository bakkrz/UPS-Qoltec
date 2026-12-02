#!/usr/bin/env python3
"""
-----
by bakkrz@github
2026 - version 1.0
------
Odczyt danych z UPS Qoltec 53770 (CH340 USB-serial, protokół Megatec/Q1).

Instalacja:   pip install pyserial
Uruchomienie: python3 qoltec_ups.py                -> jednorazowy odczyt
              python3 qoltec_ups.py --json         -> wynik jako JSON
              python3 qoltec_ups.py --port /dev/ttyUSB0
              python3 qoltec_ups.py --beep         -> przełącza buzzer (Q)
              python3 qoltec_ups.py --test         -> test baterii 10 s (T)
              python3 qoltec_ups.py --test-low     -> test do niskiego stanu baterii (TL)
              python3 qoltec_ups.py --test-minutes 5
              python3 qoltec_ups.py --cancel-test  -> anuluj test (CT)
              python3 qoltec_ups.py --shutdown 0.5 -> wyłączenie za 0.5 min (S.5)
              python3 qoltec_ups.py --shutdown 2 --restore 10
                                                   -> wyłącz za 2 min, włącz po 10 min (S02R0010)
              python3 qoltec_ups.py --cancel-shutdown -> anuluj wyłączenie (C)

Uprawnienia: użytkownik musi należeć do grupy 'dialout' (Debian/Ubuntu):
    sudo usermod -aG dialout $USER   (i ponowne zalogowanie)
"""

import argparse
import glob
import json
import sys
import time

import serial  # pyserial

BAUDRATE = 2400  # standard Megatec; część modeli używa 9600
TIMEOUT = 2.0
TERMINATOR = b"\r"  # standard Megatec; autodetekcja sprawdza też CR+LF
DEBUG = False


def num(s, cast=float):
    """Zamienia tekst na liczbę; pola typu '--.-' (brak czujnika) -> None."""
    try:
        return cast(s)
    except ValueError:
        return None

STATUS_BITS = [
    ("utility_fail", "Awaria zasilania sieciowego (praca z baterii)"),
    ("battery_low", "Niski stan baterii"),
    ("bypass_boost_buck", "Tryb Bypass / Boost / Buck (AVR)"),
    ("ups_failed", "Awaria UPS"),
    ("ups_type_standby", "Typ: standby (0 = online)"),
    ("test_in_progress", "Trwa test baterii"),
    ("shutdown_active", "Aktywne zaplanowane wyłączenie"),
    ("beeper_on", "Buzzer włączony"),
]


def find_ports():
    return sorted(glob.glob("/dev/ttyUSB*") + glob.glob("/dev/ttyACM*"))


def send(ser, cmd, expect_reply=True, term=None, timeout=None):
    """Wysyła komendę i zwraca odpowiedź (str) lub None."""
    term = term or TERMINATOR
    ser.reset_input_buffer()
    ser.write(cmd.encode("ascii") + term)
    ser.flush()
    if DEBUG:
        print(f"[debug] -> {cmd.encode('ascii') + term!r}", file=sys.stderr)
    if not expect_reply:
        return None
    old = ser.timeout
    if timeout:
        ser.timeout = timeout
    raw = ser.read_until(b"\r")
    ser.timeout = old
    time.sleep(0.05)
    ser.reset_input_buffer()  # zrzuć ewentualne "\n" po odpowiedzi
    if DEBUG:
        print(f"[debug] <- {raw!r}", file=sys.stderr)
    if not raw:
        return None
    return raw.decode("ascii", errors="replace").strip()


def query(ser, cmd, validator, terms=None, tries=4, wait=3.0, gap=1.0):
    """Wysyła komendę z ponawianiem. Zwraca (linia, sparsowane, użyty_terminator)
    albo (None, None, None).

    Ten UPS bywa kapryśny (odpowiada z opóźnieniem albo nie na każde zapytanie),
    więc bufora NIE czyścimy między próbami - spóźniona odpowiedź też się liczy.
    """
    terms = terms or [TERMINATOR]
    old = ser.timeout
    ser.timeout = wait
    try:
        ser.reset_input_buffer()
        for attempt in range(tries):
            term = terms[attempt % len(terms)]
            ser.write(cmd.encode("ascii") + term)
            ser.flush()
            if DEBUG:
                print(f"[debug] -> {cmd.encode('ascii') + term!r} (próba {attempt + 1}/{tries})",
                      file=sys.stderr)
            deadline = time.time() + wait
            while time.time() < deadline:
                raw = ser.read_until(b"\r")
                if DEBUG:
                    print(f"[debug] <- {raw!r}", file=sys.stderr)
                if not raw:
                    break  # timeout
                line = raw.decode("ascii", errors="replace").strip()
                parsed = validator(line)
                if parsed:
                    return line, parsed, term
            time.sleep(gap)
    finally:
        ser.timeout = old
    return None, None, None


def parse_q1(resp):
    # (MMM.M NNN.N PPP.P QQQ RR.R S.SS TT.T b7b6b5b4b3b2b1b0
    if not resp or not resp.startswith("("):
        return None
    p = resp[1:].split()
    if len(p) < 8:
        return None
    bits = p[7]
    status = {}
    for i, (key, _desc) in enumerate(STATUS_BITS):
        status[key] = (bits[i] == "1") if i < len(bits) else None
    return {
        "input_voltage_V": num(p[0]),
        "input_fault_voltage_V": num(p[1]),
        "output_voltage_V": num(p[2]),
        "load_percent": num(p[3], int),
        "input_frequency_Hz": num(p[4]),
        "battery_voltage_V": num(p[5]),
        "temperature_C": num(p[6]),  # None, gdy UPS zwraca '--.-'
        "status_bits": bits,
        "status": status,
    }


def parse_f(resp):
    # #MMM.M QQQ SS.SS RR.R
    if not resp or not resp.startswith("#"):
        return None
    p = resp[1:].split()
    if len(p) < 4:
        return None
    return {
        "rated_voltage_V": num(p[0]),
        "rated_current_A": num(p[1]),
        "rated_battery_voltage_V": num(p[2]),
        "rated_frequency_Hz": num(p[3]),
    }


def parse_i(resp):
    # #Company_name UPS_model Version  (pola po 15/10/10 znaków)
    if not resp or not resp.startswith("#"):
        return None
    body = resp[1:]
    if len(body) >= 36:
        return {
            "manufacturer": body[0:15].strip(),
            "model": body[16:26].strip(),
            "version": body[27:].strip(),
        }
    return {"raw": body.strip()}


def open_port(port, baud):
    return serial.Serial(
        port=port, baudrate=baud, bytesize=8, parity="N", stopbits=1, timeout=TIMEOUT
    )


def autodetect(port_arg, baud_arg=None):
    global TERMINATOR
    ports = [port_arg] if port_arg else find_ports()
    if not ports:
        sys.exit("Nie znaleziono portu szeregowego (/dev/ttyUSB*). Sprawdź kabel i uprawnienia.")
    bauds = [baud_arg] if baud_arg else [BAUDRATE, 9600]
    for port in ports:
        for baud in bauds:
            try:
                ser = open_port(port, baud)
            except serial.SerialException as e:
                print(f"[!] {port}: {e}", file=sys.stderr)
                break
            time.sleep(1.0)  # CH340 po otwarciu portu / "wybudzenie" UPS-a
            _line, q1, term = query(ser, "Q1", parse_q1, terms=[b"\r", b"\r\n"], tries=8)
            if q1:
                TERMINATOR = term
                return ser, port, baud
            if DEBUG:
                print(f"[debug] {port} @ {baud}: brak poprawnej odpowiedzi", file=sys.stderr)
            ser.close()
    sys.exit("UPS nie odpowiada na komendę Q1. Uruchom z --debug i sprawdź port, kabel i prędkość.")


def read_all(ser, extra=False):
    data = {}
    _l, q1, _t = query(ser, "Q1", parse_q1, tries=5)
    if q1:
        data["live"] = q1
    _l, f, _t = query(ser, "F", parse_f, tries=2, wait=2.0)
    if f:
        data["ratings"] = f
    # 'I' nie jest obsługiwane przez wszystkie modele (Qoltec 53770 nie odpowiada)
    _l, i, _t = query(ser, "I", lambda l: None if l[1:2].isdigit() else parse_i(l),
                      tries=1, wait=1.5)
    if i:
        data["info"] = i
    # Szacunkowy poziom naładowania z napięcia baterii (UPS tego nie podaje).
    # Założenie: ogniwa ołowiowe, 2 V/ogniwo; 1,66 V = 0%, 2,25 V = 100% (jak w NUT).
    if q1 and f and q1.get("battery_voltage_V") and f.get("rated_battery_voltage_V"):
        cells = f["rated_battery_voltage_V"] / 2
        lo, hi = 1.66 * cells, 2.25 * cells
        pct = (q1["battery_voltage_V"] - lo) / (hi - lo) * 100
        q1["battery_charge_estimate_percent"] = round(max(0.0, min(100.0, pct)))
    if extra:
        # Dodatkowe, niestandardowe komendy - nie każdy model je obsługuje
        found = {}
        for cmd in ("QS", "QBV", "QFS", "QWS", "QMD", "QVFW", "QGS"):
            line, _p, _t = query(ser, cmd, lambda l: l or None, tries=1, wait=1.5)
            if line:
                found[cmd] = line
        if found:
            data["extra_raw"] = found
    return data


def print_human(data, port, baud):
    print(f"Port: {port} @ {baud} baud\n")
    if "info" in data:
        print("== Informacje o urządzeniu ==")
        for k, v in data["info"].items():
            print(f"  {k}: {v}")
        print()
    if "ratings" in data:
        print("== Parametry znamionowe ==")
        for k, v in data["ratings"].items():
            print(f"  {k}: {v}")
        print()
    if "live" in data:
        live = data["live"]
        print("== Odczyt bieżący ==")
        for k, v in live.items():
            if k not in ("status", "status_bits"):
                print(f"  {k}: {v}")
        print(f"  status_bits: {live['status_bits']}")
        print("\n== Status ==")
        for (key, desc) in STATUS_BITS:
            val = live["status"].get(key)
            print(f"  [{'x' if val else ' '}] {desc}")
        print()
    if "extra_raw" in data:
        print("== Dodatkowe odpowiedzi (surowe) ==")
        for k, v in data["extra_raw"].items():
            print(f"  {k}: {v}")


def main():
    ap = argparse.ArgumentParser(description="Qoltec 53770 UPS - odczyt i sterowanie (Megatec)")
    ap.add_argument("--port", help="np. /dev/ttyUSB0 (domyślnie autodetekcja)")
    ap.add_argument("--json", action="store_true", help="wynik w formacie JSON")
    ap.add_argument("--baud", type=int, help="wymuś prędkość (domyślnie 2400, potem 9600)")
    ap.add_argument("--extra", action="store_true", help="odpytaj też dodatkowe komendy (QS, QBV, ...)")
    ap.add_argument("--debug", action="store_true", help="pokaż surowe bajty wysyłane i odbierane")
    ap.add_argument("--beep", action="store_true", help="przełącz buzzer (Q)")
    ap.add_argument("--test", action="store_true", help="test baterii 10 s (T)")
    ap.add_argument("--test-low", action="store_true", help="test do niskiego stanu baterii (TL)")
    ap.add_argument("--test-minutes", type=int, help="test baterii przez n minut (Tn)")
    ap.add_argument("--cancel-test", action="store_true", help="anuluj test (CT)")
    ap.add_argument("--shutdown", type=float, help="wyłącz UPS za n minut (np. 0.5, 2)")
    ap.add_argument("--restore", type=int, help="z --shutdown: włącz ponownie po n minutach")
    ap.add_argument("--cancel-shutdown", action="store_true", help="anuluj wyłączenie (C)")
    args = ap.parse_args()

    global DEBUG
    DEBUG = args.debug
    ser, port, baud = autodetect(args.port, args.baud)

    try:
        # Komendy sterujące (bez odpowiedzi)
        if args.beep:
            send(ser, "Q", expect_reply=False)
        if args.test:
            send(ser, "T", expect_reply=False)
        if args.test_low:
            send(ser, "TL", expect_reply=False)
        if args.test_minutes:
            send(ser, f"T{args.test_minutes:02d}", expect_reply=False)
        if args.cancel_test:
            send(ser, "CT", expect_reply=False)
        if args.cancel_shutdown:
            send(ser, "C", expect_reply=False)
        if args.shutdown is not None:
            if args.shutdown < 1:
                n = f".{int(round(args.shutdown * 10))}"  # S.3 = 0.3 min
            else:
                n = f"{int(args.shutdown):02d}"
            cmd = f"S{n}"
            if args.restore is not None:
                cmd += f"R{args.restore:04d}"
            send(ser, cmd, expect_reply=False)

        if any([args.beep, args.test, args.test_low, args.test_minutes,
                args.cancel_test, args.cancel_shutdown, args.shutdown is not None]):
            time.sleep(1)

        data = read_all(ser, args.extra)
    finally:
        ser.close()

    if args.json:
        print(json.dumps({"port": port, "baudrate": baud, **data}, indent=2, ensure_ascii=False))
    else:
        print_human(data, port, baud)


if __name__ == "__main__":
    main()