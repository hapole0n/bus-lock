function z = pc_zamek(port, baud)
% pc_zamek - polaczenie pc <-> lewa plytka (most przez sci_a) <-> zamek
%
% z = pc_zamek("COM7")   otwiera port, po kazdym wgraniu programu wywolac jeszcze raz
% z.tx(65)               wysyla bajt (albo kilka: z.tx([1 2 3]), albo tekst: z.tx('abc'))
% z.text()               odebrany tekst (bez 00 i ff)
% z.log()                wszystko co przyszlo, hex i tekst
% z.save("plik.txt")     zapis do pliku
% z.clear()              czysci odebrane dane
% z.mb(23, 11, 17)       modbus: slave 23, adres 11, 17 rejestrow
% z.mbtext()             dekoduje odpowiedz modbus jeszcze raz
% z.close()              zamyka port

    if nargin < 2
        baud = 9600;   % tak samo jak sci_a w modelu
    end
    port = string(port);

    % zamkniecie starego polaczenia, ktore zostaje po wgraniu programu
    try
        stary = serialportfind(Port=port);
        delete(stary);
    catch
    end

    s = serialport(port, baud, "Timeout", 0.5);
    flush(s);
    s.UserData = struct("odebrane", uint8([]), "zapytanie", []);
    configureCallback(s, "byte", 1, @odbior);

    z.s = s;
    z.tx = @(dane) wyslij(s, dane);
    z.text = @() pokaz_tekst(s);
    z.log = @() pokaz_log(s);
    z.save = @(nazwa) zapisz(s, nazwa);
    z.clear = @() wyczysc(s);
    z.mb = @(varargin) mb_czytaj(s, varargin{:});
    z.mbtext = @() mb_dekoduj(s);
    z.close = @() zamknij(s);

    fprintf('nasluchuje %s, %d baud\n', port, baud);
end

function odbior(s, ~)
    n = s.NumBytesAvailable;
    if n == 0
        return
    end
    b = uint8(read(s, n, "uint8"));
    u = s.UserData;
    u.odebrane = [u.odebrane, b(:).'];
    s.UserData = u;
    fprintf('<- %-47s | %s\n', na_hex(b), na_tekst(b));
end

function wyslij(s, dane)
    if ischar(dane) || isstring(dane)
        dane = double(char(dane));
    end
    dane = uint8(dane(:).');
    write(s, dane, "uint8");
    fprintf('-> %-47s | %s\n', na_hex(dane), na_tekst(dane));
end

function pokaz_tekst(s)
    b = s.UserData.odebrane;
    t = b(b ~= 0 & b ~= 255);   % 00 i ff to puste odczyty
    fprintf('odebrano bajtow: %d\n%s\n', numel(b), na_tekst(t));
end

function pokaz_log(s)
    b = s.UserData.odebrane;
    fprintf('odebrano bajtow: %d\nhex:   %s\ntekst: %s\n', numel(b), na_hex(b), na_tekst(b));
end

function zapisz(s, nazwa)
    b = s.UserData.odebrane;
    t = b(b ~= 0 & b ~= 255);
    f = fopen(nazwa, 'w');
    fprintf(f, 'hex:\n%s\n\ntekst:\n%s\n', na_hex(b), na_tekst(t));
    fclose(f);
    fprintf('zapisano %s (%d bajtow)\n', nazwa, numel(b));
end

function wyczysc(s)
    u = s.UserData;
    u.odebrane = uint8([]);
    s.UserData = u;
end

function zamknij(s)
    try
        configureCallback(s, "off");
        delete(s);
    catch
    end
    disp('port zamkniety');
end

function mb_czytaj(s, slave, adres, ile, funkcja)
    if nargin < 5
        funkcja = 3;   % 3 = odczyt rejestrow holding
    end
    req = [slave, funkcja, floor(adres/256), mod(adres,256), floor(ile/256), mod(ile,256)];
    c = crc16(req);
    req = [req, mod(c,256), floor(c/256)];   % crc: najpierw mlodszy bajt

    u = s.UserData;
    u.odebrane = uint8([]);
    u.zapytanie = [slave, funkcja];
    s.UserData = u;

    fprintf('modbus: slave %d, funkcja %d, adres %d, rejestrow %d\n', slave, funkcja, adres, ile);
    wyslij(s, req);

    % czekamy max 20 s na odpowiedz
    t0 = tic;
    while toc(t0) < 20
        pause(0.2);
        b = double(s.UserData.odebrane);
        if numel(b) >= 5 + 2*ile
            break
        end
        k = szukaj(b, slave, funkcja + 128);
        if k > 0 && numel(b) >= k + 4
            break   % przyszedl blad modbus
        end
    end
    mb_dekoduj(s);
end

function mb_dekoduj(s)
    u = s.UserData;
    if isempty(u.zapytanie)
        disp('najpierw wyslij zapytanie: z.mb(slave, adres, ile)');
        return
    end
    slave = u.zapytanie(1);
    funkcja = u.zapytanie(2);
    b = double(u.odebrane);

    % blad: [slave, funkcja+128, kod, crc, crc]
    % kody: 1 zla funkcja, 2 zly adres, 3 zla ilosc, 4 blad urzadzenia
    k = szukaj(b, slave, funkcja + 128);
    if k > 0 && numel(b) >= k + 2
        fprintf('blad modbus, kod %d\n', b(k+2));
        return
    end

    % odpowiedz: [slave, funkcja, n, n bajtow danych, crc, crc]
    k = szukaj(b, slave, funkcja);
    if k == 0 || numel(b) < k + 2
        fprintf('brak odpowiedzi (odebrano bajtow: %d), sprobuj z.mbtext() za chwile\n', numel(b));
        return
    end
    n = b(k+2);
    koniec = k + 2 + n + 2;
    if numel(b) < koniec
        fprintf('odpowiedz niepelna: %d z %d bajtow, sprobuj z.mbtext() za chwile\n', numel(b) - k + 1, n + 5);
        dane = b(k+3:end);
    else
        dane = b(k+3 : k+2+n);
        if crc16(b(k : k+2+n)) == b(koniec-1) + 256*b(koniec)
            disp('crc ok');
        else
            disp('crc sie nie zgadza');
        end
    end

    dane = dane(1 : 2*floor(numel(dane)/2));
    rej = dane(1:2:end)*256 + dane(2:2:end);   % rejestr = starszy*256 + mlodszy
    fprintf('rejestry (%d): %s\n', numel(rej), sprintf('%d ', rej));
    fprintf('tekst: %s\n', na_tekst(dane(dane ~= 0)));
end

function k = szukaj(b, a, f)
    % szuka poczatku odpowiedzi: bajt a, potem bajt f
    k = 0;
    for i = 1:numel(b) - 1
        if b(i) == a && b(i+1) == f
            k = i;
            return
        end
    end
end

function c = crc16(bajty)
    c = uint16(65535);
    for i = 1:numel(bajty)
        c = bitxor(c, uint16(bajty(i)));
        for j = 1:8
            if bitand(c, uint16(1))
                c = bitxor(bitshift(c, -1), uint16(40961));   % 0xa001
            else
                c = bitshift(c, -1);
            end
        end
    end
    c = double(c);
end

function t = na_hex(b)
    t = strtrim(sprintf('%02x ', b));
end

function t = na_tekst(b)
    b = double(b);
    b(b < 32 | b > 126) = '.';   % niedrukowalne znaki jako kropka
    t = char(b);
end
