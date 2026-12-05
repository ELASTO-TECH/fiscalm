"""Minimal one-page text PDFs that pdftotext reads: synthetic invoices, BT and Wise statements for tests."""

from __future__ import annotations

import pikepdf


def text_pdf(lines: list[str], *, font: str = "Helvetica") -> bytes:
    def esc(s: str) -> str:
        return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    stream = "BT /F1 11 Tf 50 800 Td 14 TL " + " ".join(f"({esc(x)}) '" for x in lines) + " ET"
    data = stream.encode("cp1252", "replace")
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(data) + data + b"\nendstream",
        f"<< /Type /Font /Subtype /Type1 /BaseFont /{font} /Encoding /WinAnsiEncoding >>".encode("ascii"),
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % off for off in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return bytes(out)


def bt_statement(
    path,
    cui: str,
    period: tuple[str, str],
    accounts,
    password: str | None = "synthetic",
    pages=False,
    final="same page",
):
    """A synthetic encrypted BT statement PDF laid out as pdftotext reads BT's: the holder's CUI, the period
    (dd/mm/yyyy, dd/mm/yyyy) and one section per account, (currency, iban, opening, lines[, its own period printed
    above it: (first, last), or (day,) with its number after it, as older daily statements print]), each line
    (dd/mm/yyyy, reference, Decimal amount: below zero a debit). `password=None`: a plain PDF, as BT24 downloads.
    `pages`: each section on a page of its own, as a statement of several months prints them. `final`: "next page"
    prints the final balance after the page footer and the bank's info block, "missing" leaves it out."""

    def at(text: str, amount, end: int) -> str:  # an amount right-aligned under its column (Debit ends at 68)
        shown = f"{abs(amount):,.2f}"
        return text.ljust(end - len(shown)) + shown

    sheets = [["BANCA TRANSILVANIA S.A.", f"CUI:{cui}"]]
    if not accounts or len(accounts[0]) < 5:  # the file's period, unless each section prints its own
        sheets[0] += [f"EXTRAS CONT Numarul: 6 din {period[0]} - {period[1]}"]
    for n, (currency, iban, opening, moves, *own) in enumerate(accounts):
        if pages and n:  # each month's statement printed whole: its own header first
            sheets.append(["BANCA TRANSILVANIA S.A.", f"CUI:{cui}"])
        lines = sheets[-1]
        lines += [f"EXTRAS CONT Numarul: {(own + [6])[1]} din {' - '.join(own[0])}"] if own else []
        debit = sum((-a for *_, a in moves if a < 0), opening * 0)
        credit = sum((a for *_, a in moves if a > 0), opening * 0)
        lines += ["CONT 123 Valuta", f"{currency} Cod IBAN: {iban}"]
        lines += ["Data Descriere".ljust(63) + "Debit".rjust(5) + "Credit".rjust(16)]
        lines += [at(" " * 12 + "SOLD ANTERIOR", opening, 68)]
        for day, ref, amount in moves:
            lines += [
                at(f"{day} Transfer", amount, 68 if amount < 0 else 84),
                f"Plata;Synthetic Partner SRL;REF: {ref}",
            ]
        lines += [at(at(" " * 12 + "RULAJ TOTAL CONT", debit, 68), credit, 84)]
        if final != "same page":  # the footer, then a new page: the bank's info block, no column header
            lines += ["BANCA TRANSILVANIA S.A. - synthetic footer".ljust(80) + "4/5"]
            sheets.append([" " * 30 + "BANCA TRANSILVANIA", " " * 30 + "Info clienti: 0800 000 000"])
            lines = sheets[-1]
            lines += [" " * 30 + "Tiparit: 2026-11-01 20:26:35", ""]
        if final != "missing":
            lines += [at(" " * 12 + "SOLD FINAL CONT", opening + credit - debit, 68)]
    with pikepdf.Pdf.new() as pdf:
        font = pikepdf.Dictionary(Type=pikepdf.Name.Font, Subtype=pikepdf.Name.Type1, BaseFont=pikepdf.Name.Courier)
        font = pdf.make_indirect(font)
        for lines in sheets:
            page = pdf.add_blank_page(page_size=(612, 72 + 12 * len(lines)))
            page.Resources = pikepdf.Dictionary(Font=pikepdf.Dictionary(F1=font))
            top = 36 + 12 * len(lines)
            text = f"BT /F1 10 Tf 12 TL 40 {top} Td " + " ".join("(" + ln + ") Tj T*" for ln in lines) + " ET"
            page.Contents = pdf.make_stream(text.encode())
        crypt = pikepdf.Encryption(owner="synthetic-owner", user=password, R=6) if password else False
        pdf.save(path, encryption=crypt)
    return path


def wise_statement(path, holder: str, period: tuple[str, str], currency: str, opening, moves, *, iban=None, jar=None):
    """A synthetic Wise statement PDF of one balance, laid out as pdftotext reads Wise's: issuer block, title, period,
    holder (with the IBAN beside it when given), closing balance, then the lines newest first with the balance after
    each. `moves`: oldest first, (day as "5 October 2026", description, signed Decimal, details after the day)."""
    return _pages(path, [wise_page(holder, period, currency, opening, moves, iban=iban, jar=jar)])


def wise_page(holder, period, currency, opening, moves, *, iban=None, jar=None) -> list[str]:
    def right(text: str, value: str, end: int) -> str:
        return text.ljust(end - len(value)) + value

    name = f"'{jar}' {currency}" if jar else currency
    tz = " [GMT+02:00]"
    lines = ["  Wise Europe SA", "  Rue du Trone 100, 3rd floor", "  Brussels", "  1050", "  Belgium", ""]
    lines += [f"  {name} statement", f"  {period[0]}{tz} - {period[1]}{tz}", "", "  Generated on: 3 November 2026", ""]
    lines += ["   Account Holder".ljust(75) + "IBAN".ljust(36) + "Swift/BIC" if iban else "   Account Holder"]
    lines += [(f"   {holder}".ljust(75) + iban.ljust(36) + "TRWIBEB1XXX") if iban else f"   {holder}"]
    lines += ["   STR. EXEMPLU NR. 1", "   EXEMPLU", "   123456", "   Romania", ""]
    balance, rows = opening, []
    for day, what, amount, rest in moves:
        balance += amount
        shown = f"{amount:,.2f}"
        rows.append(
            [
                right(right(f"  {what}", shown, 107 if amount > 0 else 126), f"{balance:,.2f}", 144),
                f"  {day} | {rest}",
                "",
            ]
        )
    lines += [right(f"   {name} on {period[1]}{tz}", f"{balance:,.2f} {currency}", 141), ""]
    lines += [right(right(right("  Description", "Incoming", 106), "Outgoing", 125), "Amount", 143), ""]
    lines += [ln for row in reversed(rows) for ln in row]
    lines += [
        "   Wise is the trading name of Wise Europe SA, a Payment Institution authorised by the National Bank of Belgium",
        "   registered number 0713629988 and registered office at Rue Du Trone 100, 3rd floor, 1050, Brussels, Belgium.",
        "   Need help? Visit wise.com/help",
        "",
        "ref:00000000-0000-4000-8000-000000000001".ljust(140) + "1/1",
    ]
    return lines


def _pages(path, sheets):
    with pikepdf.Pdf.new() as pdf:
        font = pikepdf.Dictionary(
            Type=pikepdf.Name.Font,
            Subtype=pikepdf.Name.Type1,
            BaseFont=pikepdf.Name.Courier,
            Encoding=pikepdf.Name.WinAnsiEncoding,
        )
        font = pdf.make_indirect(font)
        for lines in sheets:
            page = pdf.add_blank_page(page_size=(960, 72 + 12 * len(lines)))
            page.Resources = pikepdf.Dictionary(Font=pikepdf.Dictionary(F1=font))
            top = 36 + 12 * len(lines)
            esc = [ln.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") for ln in lines]
            text = f"BT /F1 10 Tf 12 TL 40 {top} Td " + " ".join("(" + ln + ") Tj T*" for ln in esc) + " ET"
            page.Contents = pdf.make_stream(text.encode("latin-1"))
        pdf.save(path)
    return path
