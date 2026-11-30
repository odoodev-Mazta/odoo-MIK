"""Pembaca sheet bulanan "Jurnal Umum" menjadi daftar transaksi."""
import datetime
import re

MONTHS = ['JAN', 'FEB', 'MAR', 'APR', 'MEI', 'JUN', 'JUL', 'AGS', 'SEP', 'OKT', 'NOV', 'DES']


def month_sheets(sheet_names, year):
    """{bulan: nama sheet} untuk sheet seperti 'JAN 26', 'APRL 26', 'MEI 26 '."""
    result = {}
    short = '%02d' % (year % 100)
    for name in sheet_names:
        match = re.match(r'^\s*([A-Za-z]{3,4})\s*%s\s*$' % short, name)
        if match and match.group(1).upper()[:3] in MONTHS:
            result[MONTHS.index(match.group(1).upper()[:3]) + 1] = name
    return result


def _amount(value):
    return value if isinstance(value, (int, float)) else 0.0


def _text(value):
    return '' if value is None else str(value).strip()


def _code(value):
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return _text(value)


def _date(value, month, year):
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    # Tanggal diketik sebagai teks ('01 APRL 26', '28 JU 26'): bulan & tahun mengikuti sheet.
    match = re.match(r'^\s*(\d{1,2})\s*[A-Za-z]+\s*(?:\d{2,4})?\s*$', _text(value))
    if match:
        try:
            return datetime.date(year, month, int(match.group(1)))
        except ValueError:
            return None
    return None


def read_sheet(rows, month, year):
    """Transaksi dalam satu sheet. Satu transaksi dimulai di baris bertanggal setelah
    transaksi sebelumnya seimbang. Baris di bawah baris total hanya diambil bila
    tanggalnya masih di bulan sheet (sisanya blok contoh/penyusutan lama)."""
    header = column = None
    for index, row in enumerate(rows[:20]):
        for position, cell in enumerate(row):
            if _text(cell).upper() == 'KODE':
                header, column = index, position
                break
        if header is not None:
            break
    if header is None or column < 3:
        return None

    groups, current, balance, below_total = [], [], 0.0, False

    def close():
        if current:
            first = current[0]['date']
            in_month = first and (first.year, first.month) == (year, month)
            if not current[0]['below_total'] or in_month:
                groups.append(list(current))
            current.clear()

    for number, row in enumerate(rows[header + 1:], header + 2):
        row = list(row) + [None] * (column + 6 - len(row))
        raw_date = row[column - 3]
        code, name = _code(row[column]), _text(row[column + 1])
        debit, credit = _amount(row[column + 4]), _amount(row[column + 5])
        if _text(raw_date).upper() == 'TANGGAL':
            close()
            below_total = True
            balance = 0.0
            continue
        if code.upper() in ('KODE', 'POS AKUN') or not (debit or credit):
            continue
        description = _text(row[column - 1])
        if not code and not name and not description and debit and credit:
            close()
            below_total = True
            balance = 0.0
            continue
        if raw_date not in (None, '') and current and abs(balance) < 0.5:
            close()
            balance = 0.0
        current.append({
            'row': number,
            'date': _date(raw_date, month, year),
            'ref': _text(row[column - 2]),
            'description': description,
            'code': code,
            'account_name': name,
            'debit': debit,
            'credit': credit,
            'below_total': below_total,
        })
        balance += debit - credit
    close()
    return groups
