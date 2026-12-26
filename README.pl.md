[English](README.md) | **Polski**

![Bus Lock: oscyloskop czyta UART, SPI, CAN i Modbus, a cztery zamki otwierają się po kolei](docs/assets/banner.gif)

[![CI](https://github.com/hapole0n/bus-lock/actions/workflows/ci.yml/badge.svg)](https://github.com/hapole0n/bus-lock/actions/workflows/ci.yml)
[![Licencja: MIT](https://img.shields.io/badge/licencja-MIT-000080)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-008080)](pyproject.toml)
[![TI C2000 i Simulink](https://img.shields.io/badge/TI%20C2000-Simulink-d02020)](coursework)

W listopadzie 2026 w trzyosobowym zespole otworzyliśmy zamek zrobiony z płytki TI LaunchPad. Ma cztery poziomy: UART,
SPI, CAN i Modbus RTU, a na każdym wysyła wiadomość z kluczem i ustawieniami następnego poziomu.
To repozytorium jest programową wersją tego ćwiczenia: zamek ma klucze, które sam wymyśliłem, przewody dają napięcia,
dekodery zaczynają od próbek, a solver otwiera kolejne poziomy. Otworzył 2400 z 2400 losowych zamków na dobrych i złych
przewodach.

![Całe rozwiązanie: przebieg, odczytane bajty, dziennik i cztery zamki](docs/assets/solve.gif)

Film pokazuje jedno uruchomienie solvera: 18 pomiarów, 272 480 próbek, 377 ms na magistrali.

## Wyniki

| Co sprawdziłem | Wynik |
|---|---|
| Losowe zamki: bez szumu, szum 0,05 V, 0,3 V i 0,5 V, zegar wolniejszy i szybszy o 1 %, ruchome zbocza, 8 próbek na bit | 2400 z 2400 |
| Nagrania płytki STM32: prędkość i format UART znalezione bez podpowiedzi, od 1200 do 921600 bodów | 15 z 15 |
| Nagrania ATmega32: licznik wysyłany przez SPI we wszystkich czterech trybach zegara | 25 416 słów, 0 przeskoków |
| Nagrania płytki MCP2515: CAN z identyfikatorami 11 i 29 bitów | 22 ramki, wszystkie sumy kontrolne poprawne |
| Nagrania trzech urządzeń Modbus RTU | 136 ramek, wszystkie sumy kontrolne poprawne |
| Ten sam wynik co w dekoderach sigrok | 140 z 140 moich przebiegów, 23 z 26 nagrań |
| Jeden błędny bit w ramce CAN, od identyfikatora do sumy kontrolnej | 20 912 przypadków, 0 przeoczonych |
| Ustawienia zegarów z zajęć porównane ze wzorami | 6 z 6 zgodnych |

Nagrania nie są moje, pochodzą ze zbioru [sigrok-dumps](tests/captures/README.md), który należy do domeny publicznej.
W trzech z nich sigrok daje inny wynik. W dwóch plikach SPI gubi słowa, bo sygnał wyboru układu rośnie w tej samej próbce,
w której jest ostatnie zbocze zegara, a licznik w danych pokazuje, że u mnie nie brakuje żadnego słowa. Trzecie nagranie to
magistrala NMEA 2000, na której przypadają tylko dwie próbki na bit: ja czytam 97 ze 113 ramek, sigrok 11.

![Szum i błąd zegara, które wytrzymują dekodery](docs/assets/noise_and_clock.png)

Dekoder UART, który bierze jedną próbkę na bit, nie myli się do 0,35 V szumu (RMS). Mój liczy średnią z całego bitu
i wytrzymuje 1,2 V. W CAN drugi przewód przesuwa tę granicę z 0,25 V na 0,85 V. Z ustawieniem CAN z zajęć bit jest czytany
w 60 % długości, a zegar nadajnika może się różnić od -3,4 do +3,5 %. Typowy punkt próbkowania 87,5 % zostawia więcej
czasu na długie kable, ale dopuszcza tylko od -1,1 do +3,3 %.

## Na zajęciach i tutaj

| | Na zajęciach, na płytkach | Tutaj, w programie |
|---|---|---|
| Zamek | LAUNCHXL-F280049C z programem przygotowanym do ćwiczenia | `lock.py`, wszystkie klucze i teksty są wymyślone |
| Most do komputera | LAUNCHXL-F28379D, nasze modele w Simulinku | `bench.py`, most wirtualny |
| Przewody | prawdziwe, czytały je moduły SCI, SPI i CAN procesora | próbki napięć, czytają je moje dekodery |
| Komputer | skrypt w MATLAB-ie na porcie COM | `buslock` w terminalu |
| Wynik | wszystkie cztery poziomy w dwa terminy | tabela powyżej |

Haseł i wiadomości prawdziwego zamka nie ma w tym repozytorium, bo to samo ćwiczenie dostaną inni studenci.

![Dwie płytki, model mostu w Simulinku i ustawienia zegarów policzone jeszcze raz](docs/assets/stand.png)

## Jak to działa

```mermaid
flowchart LR
  L["zamek"] -- "zbocza" --> W["przewody: szum, wolne zbocza, błąd zegara"]
  W -- "próbki w woltach" --> D["dekodery: UART, SPI, CAN, Modbus"]
  D -- "bajty, ramki, błędy" --> S["solver"]
  S -- "klucz, następne ustawienia" --> L
```

1. **UART** 9600 8E1. Zamek powtarza swoją wiadomość. Solver mierzy czas między zboczami, znajduje prędkość i format,
   czeka na dwie jednakowe kopie i wysyła jeden bajt klucza.
2. **SPI** 500 kbit/s. Zamek jest układem podrzędnym, więc znak wychodzi z niego tylko wtedy, gdy most podaje zegar.
3. **CAN** 250 kbit/s. Zamek milczy, dopóki nie dostanie właściwej ramki, a potem wysyła wiadomość po osiem bajtów.
4. **Modbus RTU**. Ostatni tekst jest w rejestrach holding i widać go po odczytaniu wszystkich.

| ![Znaki UART z bitami startu, parzystości i stopu](docs/assets/uart.png) | ![Słowa SPI ze zboczami odczytu](docs/assets/spi.png) |
|---|---|
| ![Ramka CAN z bitami wstawionymi na czerwono](docs/assets/can.png) | ![Pytanie i odpowiedź Modbus](docs/assets/modbus.png) |

## Ramka CAN bit po bicie

![Ramka CAN czytana bit po bicie, bity wstawione odpadają, suma kontrolna rośnie](docs/assets/can_decode.gif)

Ramka `3E9#1F` ma 52 bity, a na przewodach jest ich 56.

1. Zero podnosi CANH i obniża CANL, a jedynka zostawia oba przewody na 2,5 V. Liczę różnicę: powyżej 0,9 V to zero,
   poniżej 0,5 V jedynka, a pomiędzy zostaje poprzedni poziom. Szum jednakowy na obu przewodach znika.
2. CAN nie ma przewodu z zegarem. Pierwsze zbocze z 1 na 0 zaczyna ramkę i odbiornik odlicza czasy bitów. Każde następne
   zbocze z 1 na 0 przesuwa jego zegar o zauważony błąd, najwyżej o SJW. Bez tego nadajnik wolniejszy o 1 % byłby czytany
   w złym miejscu już po około 60 bitach, a ramka z 8 bajtami ma ich ponad 100.
3. Po pięciu jednakowych bitach nadajnik wstawia jeden przeciwny (bit stuffing), żeby zbocza zawsze się pojawiały.
   Odbiornik go wyrzuca (na filmie jest czerwony) i liczy jako pierwszy bit następnej serii. Sześć jednakowych bitów
   oznacza błąd.
4. Po usunięciu wstawionych bitów każde pole ma swoje miejsce: 11 bitów identyfikatora, 3 flagi, 4 bity długości, dane
   i 15 bitów sumy kontrolnej.
5. Wszystkie bity do ostatniego bitu danych przechodzą przez 15-bitowy rejestr CRC. Kończy na `4BE5`, czyli na wartości,
   którą nadajnik wpisał do ramki.
6. Bit potwierdzenia nadajnik zostawia równy 1. Odbiornik, któremu suma się zgadza, zamienia go na 0.

Notatnik [can_frame_from_samples.ipynb](notebooks/can_frame_from_samples.ipynb) wykonuje każdy z tych kroków w kilku
linijkach kodu i kończy się ramką z płytki MCP2515.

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

![Prędkości SPI dla każdego dzielnika zegara](docs/assets/spi_clock.png)

## Uruchomienie

```bash
git clone https://github.com/hapole0n/bus-lock.git
cd bus-lock
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
buslock solve                        # otwiera wbudowany zamek i wypisuje każdy krok
buslock play --random 7              # samodzielne otwieranie losowego zamka, help pokazuje polecenia
buslock scope can --png can.png      # opisany przebieg z poziomu 3
buslock decode tests/captures/modbus/wizmodbus.sr modbus --line "9600 8N1"
buslock serve                        # zamek na porcie TCP 7000
pytest
```

Poziom 2 w `buslock play`: 56 pustych słów przynosi wiadomość, potem wraca klucz.

```text
bridge> spi 00 x 56
<- 4b 45 59 3d 32 36 3b 20 4e 45 58 54 3d 43 41 4e | KEY=26; NEXT=CAN
<- 3b 20 52 41 54 45 3d 32 35 30 30 30 30 3b 20 4b | ; RATE=250000; K
<- 4e 4f 43 4b 3d 33 45 39 23 31 46 3b 20 4c 49 53 | NOCK=3E9#1F; LIS
<- 54 45 4e 3d 33 35 42 00                         | TEN=35B.
KEY=26; NEXT=CAN; RATE=250000; KNOCK=3E9#1F; LISTEN=35B.
bridge> spi 26
<- 00                                              | .
* the LED blinks 3 times
```

`serve` przesyła na poziomach 1 i 2 zwykłe bajty, na poziomie 3 SLCAN, a na poziomie 4 Modbus RTU. Testy otwierają go przez
gniazdo TCP, przez python-can (`slcan`, `socket://127.0.0.1:7000`) i przez pymodbus. Polecenie `buslock config > moj.toml`
zapisuje plik zamka, który można zmienić.

Zmierzone liczby z tego opisu są w `results.json`, a `python tools/measure.py` mierzy je od nowa w około dziesięć minut.
Porównanie z sigrok jest osobnym krokiem, sposób uruchomienia opisuje `tools/crosscheck_sigrok.py`. Obrazy powstają po
`pip install -e ".[assets]"` i `python tools/make_assets.py`.

## Struktura

```text
src/buslock/   wave, digitize: zbocza, napięcia, próbki     uart, spi, can, modbus, crc: kodery i dekodery
               lock, bench, solver: ćwiczenie               timing: dzielniki modułów C2000
               scope, files, server, play, cli: obrazy, .sr .csv .vcd, port TCP, gra, polecenia
tests/         399 testów i nagrania prawdziwych urządzeń
tools/         pomiary, porównanie z sigrok, obrazy
notebooks/     jedna ramka CAN od próbek do sumy kontrolnej
coursework/    materiały z zajęć: dwa modele Simulink, ich ustawienia, zdjęcie
matlab/        skrypt na komputer z zajęć, w komentarzach zmieniłem dwa przykłady
```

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
