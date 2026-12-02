# Oprogramowanie do UPS Qoltec - testowane na modelu 53770


## qoltec_ups.py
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

## ups_tray.py

Info o UPS
![Alt UPS Qoltec application](images/info_ups_qoltec_53770.png)

ups_tray.py - ikona UPS Qoltec w zasobniku systemowym (XFCE: Obszar powiadomień).

Wymaga pliku qoltec_ups.py w tym samym katalogu.

Instalacja zależności (Debian/Ubuntu/Xubuntu):
    sudo apt install python3-gi gir1.2-gtk-3.0 python3-gi-cairo python3-serial libnotify-bin

Uruchomienie:
    python3 ups_tray.py                      # port /dev/ttyUSB0, odczyt co 5 s
    python3 ups_tray.py --port /dev/ttyUSB1 --interval 10

Ikona:  poziom wypełnienia baterii = szacowany poziom naładowania (z napięcia),
        kropka w rogu = stan:  zielona - sieć OK,  pomarańczowa - praca z baterii,
        czerwona - niski stan baterii / awaria,  szara - brak komunikacji.
Klik lewym - okno szczegółów, prawym - menu (odśwież, test baterii, buzzer).
Tooltip (najechanie myszą) pokazuje bieżące wartości.

## ups_tray_widget.py

Widget na pulpicie Xfce
![Alt UPS Qoltec widget](images/ups_qoltec_53770.png)

ups_tray_widget.py - ikona UPS Qoltec w zasobniku systemowym (XFCE: Obszar powiadomień).

Wymaga pliku qoltec_ups.py w tym samym katalogu.

Instalacja zależności (Debian/Ubuntu/Xubuntu):
    sudo apt install python3-gi gir1.2-gtk-3.0 python3-gi-cairo python3-serial libnotify-bin

Uruchomienie:
    python3 ups_tray_widget.py                      # port /dev/ttyUSB0, odczyt co 5 s
    python3 ups_tray_widget.py --port /dev/ttyUSB1 --interval 10

Widget na pulpicie:
    python3 ups_tray_widget.py --widget             # ikona w zasobniku + widget
    python3 ups_tray_widget.py --widget --no-tray   # sam widget
    (przeciąganie: lewy przycisk myszy, menu: prawy; pozycja jest zapamiętywana)

Ikona:  poziom wypełnienia baterii = szacowany poziom naładowania (z napięcia),
        kropka w rogu = stan:  zielona - sieć OK,  pomarańczowa - praca z baterii,
        czerwona - niski stan baterii / awaria,  szara - brak komunikacji.
Klik lewym - okno szczegółów, prawym - menu (odśwież, test baterii, buzzer).
Tooltip (najechanie myszą) pokazuje bieżące wartości.