[English](README.md) | **Polski**

![Bus Lock: cztery zamki otwierają się po kolei, oscyloskop pokazuje ramki, a te same bity biegną po przewodach dwóch prawdziwych płytek](docs/assets/banner.webp)

[![CI](https://github.com/hapole0n/bus-lock/actions/workflows/ci.yml/badge.svg)](https://github.com/hapole0n/bus-lock/actions/workflows/ci.yml)
[![Licencja: MIT](https://img.shields.io/badge/licencja-MIT-000080)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-008080)](pyproject.toml)
[![TI C2000 i Simulink](https://img.shields.io/badge/TI%20C2000-Simulink-d02020)](coursework)

W listopadzie 2026 w trzyosobowym zespole otworzyliśmy zamek zrobiony z płytki TI LaunchPad. Ma cztery poziomy: UART,
SPI, CAN i Modbus RTU, a każdy podaje swój klucz i ustawienia następnego. Tutaj to samo ćwiczenie jest programem: zamek ma
wymyślone kody, przewody dają napięcia, a do tego są dekodery i solver. Otworzył 2400 z 2400 losowych zamków.

Płytki na zdjęciu są prawdziwe. Światło na przewodach jest dorysowane, a sygnały na oscyloskopie pochodzą z symulacji.

![Dwie płytki z zajęć z bitami na przewodach, oscyloskop, dziennik i cztery zamki](docs/assets/solve.webp)

Światło pokazuje w zwolnieniu bity zamka z symulacji. Całe rozwiązanie to 18 pomiarów, 272 480 próbek i 377 ms
na magistrali.

## Otwórz go samodzielnie

![buslock play: losowy zamek otwierany w terminalu, obok ostatni pomiar i używane przewody](docs/assets/play.webp)

```bash
git clone https://github.com/hapole0n/bus-lock.git
cd bus-lock
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
buslock play --random 7              # gra z filmu, hint i help podpowiadają
buslock solve                        # solver otwiera wbudowany zamek i wypisuje każdy krok
buslock scope can --png can.png      # opisany przebieg z poziomu 3
buslock decode tests/captures/modbus/wizmodbus.sr modbus --line "9600 8N1"
buslock serve                        # zamek na porcie TCP 7000
pytest
```

## Wyniki

| Co sprawdziłem | Wynik |
|---|---|
| Losowe zamki: bez szumu, szum 0,05 V, 0,3 V i 0,5 V, zegar wolniejszy i szybszy o 1 %, ruchome zbocza, 8 próbek na bit | 2400 z 2400 |
| Nagrania płytki STM32: prędkość i format UART znalezione w samym sygnale, od 1200 do 921600 bodów | 15 z 15 |
| Nagrania ATmega32: licznik wysyłany przez SPI we wszystkich czterech trybach zegara | 25 416 słów, 0 przeskoków |
| Nagrania płytki MCP2515: CAN z identyfikatorami 11 i 29 bitów | 22 ramki, wszystkie sumy kontrolne poprawne |
| Nagrania trzech urządzeń Modbus RTU | 136 ramek, wszystkie sumy kontrolne poprawne |
| Ten sam wynik co w dekoderach sigrok | 140 z 140 wygenerowanych przebiegów, 23 z 26 nagrań |
| Jeden błędny bit w ramce CAN, od identyfikatora do sumy kontrolnej | 20 912 przypadków, 0 przeoczonych |
| Ustawienia zegarów z zajęć porównane ze wzorami | 6 z 6 zgodnych |

Nagrania pochodzą ze zbioru [sigrok-dumps](tests/captures/README.md), który należy do domeny publicznej, ja ich nie robiłem.
W trzech z nich sigrok daje inny wynik. W dwóch plikach SPI gubi słowa, bo sygnał wyboru układu rośnie w tej samej próbce,
w której jest ostatnie zbocze zegara, a licznik w danych pokazuje, że tutaj nie brakuje żadnego. Trzecie nagranie to
magistrala NMEA 2000 z dwiema próbkami na bit: ja czytam 97 ze 113 ramek, sigrok 11.

![Szum i błąd zegara, które wytrzymują dekodery](docs/assets/noise_and_clock.png)

Dekoder UART, który bierze jedną próbkę na bit, nie myli się do 0,35 V szumu (RMS). Ten tutaj liczy średnią z całego
bitu i wytrzymuje 1,2 V. W CAN drugi przewód przesuwa tę granicę z 0,25 V na 0,85 V.

## Cztery poziomy

**1. UART.** Zamek powtarza swoją wiadomość. Solver mierzy czas między zboczami, znajduje prędkość i format, czeka na dwie
jednakowe kopie i wysyła jeden bajt klucza.

![Dwa znaki UART z bitami startu, danych, parzystości i stopu](docs/assets/uart.png)

**2. SPI.** Zamek jest układem podrzędnym, więc znak wychodzi z niego tylko wtedy, gdy most podaje zegar.

![Dwa słowa SPI na czterech przewodach i zbocza, na których czytane są bity](docs/assets/spi.png)

**3. CAN.** Zamek milczy, dopóki nie dostanie właściwej ramki, a potem wysyła wiadomość po osiem bajtów.

![Ramka CAN z kolorowymi polami, bity wstawione są czerwone](docs/assets/can.png)

**4. Modbus RTU.** Ostatni tekst jest w rejestrach holding, po dwie litery w każdym. Zamek otwiera się po odczytaniu
wszystkich.

![Pytanie Modbus o trzy rejestry i odpowiedź](docs/assets/modbus.png)

## Ramka CAN bit po bicie

![Ramka CAN czytana bit po bicie, bity wstawione odpadają, suma kontrolna rośnie](docs/assets/can_decode.gif)

Ramka `3E9#1F` ma 52 bity, a na przewodach jest ich 56.

1. Zero podnosi CANH i obniża CANL, a jedynka zostawia oba przewody na 2,5 V. Liczę różnicę: powyżej 0,9 V to zero,
   poniżej 0,5 V jedynka, a pomiędzy zostaje poprzedni poziom. Szum jednakowy na obu przewodach znika.
2. CAN nie ma przewodu z zegarem. Każde zbocze z 1 na 0 przesuwa zegar odbiornika o zauważony błąd, najwyżej o SJW. Bez
   tego nadajnik wolniejszy o 1 % byłby czytany w złym miejscu już po około 60 bitach, a ramka z 8 bajtami ma ich ponad
   100.
3. Po pięciu jednakowych bitach nadajnik wstawia jeden przeciwny (bit stuffing), żeby zbocza zawsze się pojawiały.
   Odbiornik go wyrzuca. Sześć jednakowych bitów oznacza błąd.
4. Wszystkie bity do ostatniego bitu danych przechodzą przez 15-bitowy rejestr CRC. Kończy na `4BE5`, czyli na wartości,
   którą nadajnik wpisał do ramki, więc odbiornik zamienia bit potwierdzenia na 0.

Z naszym ustawieniem z zajęć bit jest czytany w 60 % długości, a zegar nadajnika może się różnić od -3,4 do +3,5 %. Typowe
87,5 % zostawia więcej czasu na długie kable, ale dopuszcza tylko od -1,1 do +3,3 %. Notatnik
[can_frame_from_samples.ipynb](notebooks/can_frame_from_samples.ipynb) wykonuje każdy krok w kilku linijkach kodu. Uruchamia
się go po `pip install -e ".[assets]"` poleceniem `jupyter execute notebooks/can_frame_from_samples.ipynb`.

## Na zajęciach i tutaj

![Dwie płytki, lista przewodów i model mostu w Simulinku](docs/assets/stand.png)

| | Na zajęciach, na płytkach | Tutaj, w programie |
|---|---|---|
| Zamek | LAUNCHXL-F280049C z programem przygotowanym do ćwiczenia | `lock.py`, wszystkie klucze i teksty są wymyślone |
| Most do komputera | LAUNCHXL-F28379D, nasze modele w Simulinku | `bench.py`, most wirtualny |
| Przewody | prawdziwe, czytały je moduły SCI, SPI i CAN procesora | próbki napięć, czytają je dekodery z tego repozytorium |
| Komputer | skrypt w MATLAB-ie na porcie COM | `buslock` w terminalu |
| Wynik | wszystkie cztery poziomy w dwa terminy | tabela powyżej |

Haseł i wiadomości prawdziwego zamka nie ma w tym repozytorium, bo to samo ćwiczenie dostaną inni studenci.

## Co poszło źle i co zmieniłem

| Gdzie | Co się stało | Co się zmieniło |
|---|---|---|
| Płytki, SPI | Nie dało się ustawić 500 kbit/s: przy LSPCLK 200 MHz najwolniej jest 1,56 Mbit/s | LSPCLK 50 MHz i SPIBRR 99, wszystkie możliwości pokazuje `buslock timing spi` |
| Płytki, SPI | Zamek milczał, bo układ podrzędny nadaje tylko wtedy, gdy dostaje zegar | Most wysyłał co sekundę pusty bajt, wiadomość szła około 2 minut |
| Płytki, UART | Blok odbioru dawał wartość co 0,5 ms, także gdy nic nie przyszło | Dalej idą tylko wartości ze statusem 0 |
| Płytki, UART | Dwa bloki odbioru na jednym module SCI się nie budują | Komputer na SCI_A, zamek na SCI_B |
| Płytki, CAN | Brak odpowiedzi, a dioda dalej migała trzy razy, bo w stałej z kluczem była literówka | Poprawiliśmy stałą, a solver sprawdza tu diodę po każdym kluczu |
| Kod, SPI | Most zmieniał dane na zboczu, na którym są czytane. Wyszło to, gdy zacząłem losowo przesuwać zbocza o 5 % bitu | Dane zmieniają się pół bitu wcześniej, test sprawdza czas ustalenia i podtrzymania |
| Kod, oscyloskop | Automatyczny próg dzielił cichą linię na dwa poziomy i czytał z szumu losowe słowa | Linia, która nie ma dwóch wyraźnych poziomów, nie ma zboczy |
| Kod, SPI | SPI nie ma sumy kontrolnej, więc wiadomość z jedną złą literą była przyjmowana | Solver czeka na dwie jednakowe kopie |
| Kod, CAN | Most potwierdzał ramkę, dekodował próbki drugi raz i przy silnym szumie ją gubił | Dane pochodzą z tego odczytu, który dał potwierdzenie |
| Wektory testowe | W pierwszym pliku zamiast wartości rejestrów Modbus były ich adresy | W teście zamek odpowiada na symulowanych przewodach i porównywane są bajty |

![Prędkości SPI dla każdego dzielnika zegara](docs/assets/spi_clock.png)

## Pliki i inne programy

```text
src/buslock/   wave, digitize: zbocza, napięcia, próbki     uart, spi, can, modbus, crc: kodery i dekodery
               lock, bench, solver: ćwiczenie               timing: dzielniki modułów C2000
               scope, files, server, play, cli: obrazy, .sr .csv .vcd, port TCP, gra, polecenia
tests/         448 testów i nagrania prawdziwych urządzeń
tools/         pomiary, porównanie z sigrok, obrazy i filmy, wektory testowe
docs/          vectors.json: klucze dwunastu losowych zamków jako bity, do testowania koderów w innych językach
notebooks/     jedna ramka CAN od próbek do sumy kontrolnej
coursework/    materiały z zajęć: dwa modele Simulink, ich ustawienia, zdjęcie
matlab/        skrypt na komputer z zajęć, w komentarzach zmieniłem dwa przykłady
```

`buslock serve` przesyła na poziomach 1 i 2 zwykłe bajty, na poziomie 3 SLCAN, a na poziomie 4 Modbus RTU. Testy otwierają
go przez gniazdo TCP, przez python-can i przez pymodbus. Polecenie `buslock config > moj.toml` zapisuje plik zamka, który
można zmienić.

Liczby z tego opisu są w `results.json`, a `python tools/measure.py` mierzy je od nowa w około dziesięć minut. Porównanie
z sigrok jest osobnym krokiem, opisuje go `tools/crosscheck_sigrok.py`. Obrazy i filmy powstają po
`pip install -e ".[assets]"` i `python tools/make_assets.py`.

## Ograniczenia

- Na zajęciach nikt nie nagrał przebiegów z przewodów. Zamek w programie odtwarza nasze sprawozdanie, z płytką nie miałem
  jak go porównać.
- Przewody mają biały szum, wolne i ruchome zbocza oraz błąd zegara. Nie ma odbić ani różnicy potencjałów mas.
- CAN oznacza tu wersje 2.0A i 2.0B. Nie ma CAN FD, arbitrażu między dwoma nadajnikami ani ramek błędu na magistrali.
- Dekoder SPI sam znajduje prędkość, ale tryb zegara trzeba mu podać.
- Skryptu MATLAB i modeli Simulink nie uruchamiałem tu ponownie, a kod w Pythonie nie rozmawiał z prawdziwą płytką.
- Sprawdzone na Linuksie z Pythonem 3.11 i 3.13.

## O projekcie

Przedmiot: Integracja układów (projekt), studia magisterskie, Politechnika Lubelska, listopad 2026.
Zespół na zajęciach: Oleh Kropyva, Illia Lipsha, Ihor Paukov.

Pliki z `coursework/` trafiły do gita w grudniu 2026, a każdy commit ma datę swojego pliku; wszystko inne ma datę dnia,
w którym powstało, a skrypt MATLAB z zajęć datę dnia, w którym zamieniłem w nim przykłady.

Kod: [MIT](LICENSE). Nagrania: domena publiczna. Czcionki na obrazach: Liberation i VT323, licencja SIL Open Font.
Kontakt: [mail@kropyva.com](mailto:mail@kropyva.com)
