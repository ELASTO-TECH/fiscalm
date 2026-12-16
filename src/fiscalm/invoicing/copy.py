"""Romanian wording for engine refusals, kept at the app boundary."""

from __future__ import annotations

# Exact engine messages that need different wording in the app.
REFUSALS = {
    "Cantitățile și sumele trebuie scrise ca numere zecimale finite.": "Scrie cantitățile și sumele fără separatori de mii, cu cel mult 12 zecimale. De exemplu, 1250,50.",
    "Codul de TVA al clientului trebuie să fie un cod UE sau GB/XI pentru Regatul Unit. Identificatorii fiscali din afara UE se introduc în tax_id.": "Folosește un prefix de TVA din UE sau, pentru Regatul Unit, GB ori XI. Pentru alte coduri, completează „Cod fiscal local”.",
    "Nota facturii poate avea cel mult 300 de caractere.": "Poți scrie cel mult 300 de caractere la „Mențiuni”.",
    "Categoria K necesită data livrării.": "Pentru o livrare intracomunitară, completează data livrării.",
    "Lipsește înregistrarea în scopuri de TVA în România: necunoscută, înregistrat sau nestabilit și neînregistrat.": "Alege o opțiune la „Înregistrare în scopuri de TVA în România”.",
    "Codul TVA românesc contrazice starea de neînregistrat în România. Codul sau starea înregistrării trebuie corectate.": "Ai introdus un cod de TVA românesc pentru un client declarat neînregistrat în România. Verifică opțiunea aleasă și codul de TVA.",
    "La o factură în valută, data exigibilității rămâne aceeași: cursul BNR depinde de ea.": "Pentru facturile în valută, data exigibilității stabilește cursul BNR și nu se poate modifica.",
    "Partenerul se salvează ca furnizor sau client.": "Alege dacă partenerul e client sau furnizor.",
    "Alegerile de pe factură trebuie să fie bifate sau nu.": "Verifică opțiunile bifate pe factură.",
    "Lipsește identificarea fiscală, sau clientul trebuie declarat persoană fizică.": "Completează datele de identificare fiscală ale clientului sau bifează „Persoană fizică”.",
    "Lipsește alegerea: firma este sau nu plătitoare de TVA.": "Alege dacă firma e plătitoare de TVA.",
    "Identificatorul trebuie să fie un text nevid de cel mult 128 de caractere.": "Folosește între 1 și 128 de caractere pentru identificator.",
    "This taxpayer is inactive; verify its status before invoicing.": "Contribuabilul este inactiv. Verifică starea lui înainte să emiți factura.",
    "ANAF lookup is unavailable; retry later.": "Datele ANAF nu sunt disponibile. Încearcă din nou mai târziu.",
    "Enter a Romanian CUI containing 2 to 10 digits.": "CUI-ul românesc are între 2 și 10 cifre.",
    "ANAF returned no unambiguous complete taxpayer; verify the CUI and retry.": "ANAF nu a returnat date clare și complete. Verifică CUI-ul, apoi încearcă din nou.",
}

SPV_UNKNOWN = "Nu se știe dacă factura a ajuns la ANAF. Verifică factura înainte să o trimiți din nou."
SPV_WAIT = "Nu s-a putut citi răspunsul ANAF. Verifică din nou starea facturii mai târziu."
SPV_CHANGED = "Trimiterea s-a schimbat între timp. Verifică din nou factura la ANAF."
SPV_CONFIRM = "Verifică starea facturii. Confirmă manual doar trimiterile cu rezultat necunoscut."
SPV_SEARCH = "Verifică starea facturii. Căutarea la ANAF e disponibilă doar pentru trimiterile cu rezultat necunoscut."

NOT_AN_ACCOUNT = (
    "IBAN-ul de pe factură trebuie să fie un cont al firmei. Contul se adaugă în Tranzacții, apoi se alege aici."
)
ACCOUNT_GONE = "Contul de pe factură nu este un cont curent al firmei. Alege alt cont pe factură, apoi emite-o din nou."
BANK_UNKNOWN = "Banca acestui cont nu este cunoscută. Alege contul din datele firmei pe factură sau alt cont."

ZERO_QUANTITY = "Cantitatea nu poate fi zero."
NEGATIVE_PRICE = "Prețul nu poate fi negativ."
PRODUCT_GONE = "Produsul nu mai este disponibil pentru această firmă. Alege alt produs din catalog."
BAD_GROSS_PRICE = "Prețul cu TVA nu poate fi negativ. Cota de TVA trebuie să fie între 0% și 100%."
MIXED_PRICES = "Pentru aceeași categorie și cotă de TVA, scrie toate prețurile cu TVA sau toate fără TVA."
BAD_DISCOUNT = "Reducerile depășesc totalul fără TVA pentru aceeași categorie și cotă de TVA."
BAD_REFUND = "Verifică suma de stornat. Trebuie să fie pozitivă și să nu depășească suma rămasă."
REFUND_PENDING = "Există deja o ciornă de stornare pentru liniile alese."
UNEDITABLE_REFUND = "Ciorna de stornare nu poate fi modificată. Șterge-o și creează alta."
DRAFT_CHANGED = "Ciorna s-a schimbat. Verifică din nou datele înainte de emitere."

# Only fixed messages may be shown verbatim. Never match an arbitrary prefix.
SHOWN = {
    NOT_AN_ACCOUNT,
    ACCOUNT_GONE,
    BANK_UNKNOWN,
    ZERO_QUANTITY,
    NEGATIVE_PRICE,
    PRODUCT_GONE,
    BAD_GROSS_PRICE,
    MIXED_PRICES,
    BAD_DISCOUNT,
    BAD_REFUND,
    REFUND_PENDING,
    UNEDITABLE_REFUND,
    DRAFT_CHANGED,
    "Alege între 0 și 5 zile după emitere.",
    "Pornește trimiterea automată în SPV ca să alegi ziua.",
    "Factura a fost modificată. Încearcă din nou să o trimiți.",
    "Seria lipsește.",
    "Rotunjirea prețurilor cu TVA depășește limita admisă. Verifică liniile.",
    "Data emiterii nu se schimbă.",
    "Moneda nu se schimbă.",
    "Locul livrării nu se schimbă.",
    "Returul trebuie să cuprindă toate liniile și reducerile din aceeași categorie TVA.",
    "Ciorna de stornare nu corespunde facturii inițiale.",
    "Poate fi modificată doar o factură emisă care nu a ajuns în SPV.",
    "Factura este deja încasată sau marcată.",
    "Factura are o stornare.",
    "Factura aparține unei comenzi din magazin.",
    "Factura are o încasare asociată.",
    "Țara clientului diferă de țara din adresă.",
    "Trimiterea este încă în curs. Verifică în SPV după ce se termină.",
    "Data emiterii nu poate fi înaintea ultimei facturi din serie.",
    "Seria a fost modificată. Încearcă din nou să emiți factura.",
    "Suma facturii este prea mare.",
    "Data trebuie scrisă în formatul AAAA-LL-ZZ.",
    "Factura are nevoie de o firmă configurată.",
    "Factura conține câmpuri necunoscute.",
    "Textul facturii conține caractere nepermise.",
    "Țara trebuie scrisă prin codul de două litere.",
    "Județul trebuie scris în formatul RO-XX.",
    "Pentru București, localitatea trebuie să fie SECTOR1 până la SECTOR6.",
    "CUI-ul firmei trebuie să aibă între 2 și 10 cifre.",
    "Codul de TVA al firmei trebuie să fie RO urmat de CUI.",
    "Lipsesc IBAN-ul și banca firmei.",
    "Clientul aparține altei firme.",
    "Clientul există deja pentru această firmă.",
    "Seria există deja și numărul ei nu poate fi resetat.",
    "Factura are nevoie de cel puțin o linie.",
    "Fiecare linie are nevoie de descriere, cantitate, unitate, preț și TVA.",
    "Fiecare linie are nevoie de descriere și unitate de măsură.",
    "Pentru categoria S, cota introdusă este 21% sau 11%; pentru Z/E/AE/K/G/O, se introduce 0.",
    "Categoria TVA necesită un motiv de scutire sau un cod VATEX.",
    "Un neplătitor de TVA trebuie să folosească O și scutirea conform art. 310.",
    "Descrierea și motivul scutirii pot avea cel mult 100 de caractere.",
    "Categoria TVA O nu poate fi combinată cu alte categorii.",
    "Lipsesc data emiterii, scadența, moneda sau liniile facturii.",
    "Scadența nu poate fi înaintea datei emiterii.",
    "Moneda trebuie scrisă prin codul de trei litere.",
    "Cursul trebuie să fie pozitiv și să nu fie ulterior datei emiterii.",
    "Lipsesc datele firmei pe factură.",
    "Lipsesc liniile facturii.",
    "Sumele nete sunt calculate automat.",
    "Mai întâi trebuie creată seria facturii.",
    "Clientul trebuie să fie al acestei firme.",
    "Categoriile K și G necesită un client din altă țară.",
    "Poate fi modificată doar o ciornă existentă a acestei firme.",
    "Factura nu a fost găsită.",
    "Poate fi ștearsă doar o ciornă.",
    "Poate fi emisă doar o ciornă.",
    "Data emiterii trebuie să fie data de astăzi.",
    "Seria lipsește sau nu mai are numere disponibile.",
    "Ciorna a fost deja emisă.",
    "Lipsește motivul stornării.",
    "Poți storna doar o factură inițială emisă.",
    "Așteaptă ca ANAF să accepte factura înainte să o stornezi. Corectează facturile respinse și trimite-le din nou.",
    "Data stornării nu poate fi înaintea datei facturii inițiale.",
    "Liniile alese trebuie să fie diferite și să existe pe factură.",
    "Unele dintre liniile alese au fost deja stornate.",
    "Trimiterea automată trebuie activată sau dezactivată.",
    SPV_UNKNOWN,
    "Factura se emite înainte de trimiterea în SPV.",
    "Verifică în SPV. Completează indexul valid sau confirmă că factura nu a fost trimisă.",
    SPV_CONFIRM,
    SPV_CHANGED,
    "Cursul BNR nu este disponibil. Încearcă din nou mai târziu.",
    "Cursul BNR nu poate fi căutat pentru o dată viitoare.",
    "Nu există un curs BNR anterior acestei date. Alege altă monedă sau dată.",
    "Răspunsul ANAF pentru factură are un format neașteptat.",
    "Răspunsul ANAF pentru factură nu poate fi citit.",
    "Factura trebuie emisă înainte de exportul XML.",
    "Factura trebuie emisă înainte de exportul PDF.",
    "Factura conține caractere care nu pot fi afișate în PDF.",
    "Trimiterea în SPV nu este disponibilă până la activarea instalării.",
    "ANAF nu a acceptat trimiterea. Răspunsul este în SPV.",
    "Factura este salvată. Verifică trimiterea în SPV.",
    "ANAF a respins factura. Detaliile sunt în răspunsul semnat.",
    "ANAF a respins XML-ul înainte de prelucrare.",
    SPV_WAIT,
    "Firma sau identificatorul mesajului ANAF nu este valid.",
    "Există deja un alt răspuns semnat pentru acest mesaj.",
    "Răspunsul ANAF nu conține o stare recunoscută.",
    "Identificatorul răspunsului semnat nu este valid.",
    "Răspunsul semnat nu este o arhivă ZIP.",
    "XML-ul semnat diferă de cel trimis.",
    "Factura semnată nu corespunde facturii trimise.",
    SPV_SEARCH,
    "Nu este clar care este factura trimisă. Verifică în SPV.",
    "Răspunsul BNR nu conține cursuri de schimb.",
    "Cursul sau multiplicatorul din răspunsul BNR nu este pozitiv.",
    "Răspunsul BNR nu poate fi citit. Încearcă din nou mai târziu.",
    "Pentru categoriile K și G, locul livrării trebuie să fie România (Codul fiscal, art. 275 alin. (1) lit. a).",
    "Ciorna nu are număr de factură. Numărul apare la emitere.",
    "Cursul nu corespunde ultimei publicații BNR anterioare exigibilității. Ciorna trebuie salvată din nou.",
    "Data încasării avansului trebuie să fie înaintea datei livrării.",
    "Există clienți cu aceeași identitate fiscală. Corectează-i separat înainte să salvezi.",
    "Clientul a fost modificat. Salvează din nou ciorna înainte să emiți factura.",
    "Există deja o încercare de trimitere în SPV. Verifică starea ei înainte să trimiți factura din nou.",
    "CUI-ul trebuie scris ca text.",
    "Operațiunile cu date de exigibilitate diferite necesită facturi separate.",
    "Țara se scrie cu codul ISO: GR pentru Grecia, GB pentru Regatul Unit; EL și XI sunt prefixe TVA.",
    "CUI-ul clientului trebuie să conțină cifre și o cifră de control validă.",
    "Lipsește codul de TVA al clientului plătitor de TVA.",
    "Data încasării avansului necesită o factură de avans.",
    "TVA la încasare cu tratamente diferite necesită facturi separate.",
    "Livrarea intracomunitară necesită un client din UE sau GB cu cod XI pentru bunuri.",
    "Codul de TVA al clientului trebuie să fie RO urmat de CUI.",
    "Codul de TVA al clientului trebuie să fie RO urmat de același CUI.",
    "Codul de TVA al clientului nu corespunde țării sau formatului acesteia.",
    "TVA la încasare se poate folosi doar de o firmă plătitoare de TVA.",
    "Un plătitor de TVA nu poate folosi scutirea conform art. 310.",
    "Cursul trebuie să fie pozitiv și publicat înainte de data exigibilității.",
    "Livrarea intracomunitară nu folosește data încasării avansului.",
    "Data încasării avansului nu poate fi după data emiterii.",
    "Art. 278 alin. (2) necesită un client persoană impozabilă din afara UE.",
    "Pentru categoria K, lipsește regiunea clientului (BR-RO-211).",
    "Pentru un client străin înregistrat în România, lipsesc codul TVA RO și CUI-ul românesc corespunzător.",
    "Factura nu se transmite în SPV pentru această operațiune.",
}

FIELDS = dict(
    tax_id="codul fiscal local",
    name="numele",
    street="strada",
    city="localitatea",
    country="țara",
    postal_code="codul poștal",
    reg_com="numărul din registrul comerțului",
    email="adresa de email",
    phone="telefonul",
    account_name="titularul contului",
    bank="banca",
)
for field in ("name", "street", "city", "country"):
    SHOWN.add(f"Lipsește {FIELDS[field]}.")
for field, limit in dict(
    tax_id=100,
    name=200,
    street=150,
    city=50,
    postal_code=20,
    reg_com=1000,
    email=100,
    phone=100,
    account_name=200,
    bank=100,
).items():
    SHOWN.add(f"{FIELDS[field].capitalize()} poate avea cel mult {limit} de caractere.")


def refusal(message: str) -> str:
    if message in SHOWN or message in REFUSALS.values():
        return message
    return REFUSALS.get(message, "Factura nu poate fi procesată. Verifică datele, apoi încearcă din nou.")
