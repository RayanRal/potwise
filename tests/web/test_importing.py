import re
import sqlite3
from html import unescape

from fastapi.testclient import TestClient

from tests.conftest import Save

ROW = "<STMTTRN><DTPOSTED>{day}<TRNAMT>{amount}<NAME>{name}</STMTTRN>"


def ofx(*rows: tuple[str, str, str], number: str = "1234") -> bytes:
    body = "".join(ROW.format(day=day, amount=amount, name=name) for day, amount, name in rows)
    return (
        "OFXHEADER:100\r\nDATA:OFXSGML\r\n\r\n<OFX><STMTRS><CURDEF>GBP"
        f"<BANKACCTFROM><ACCTID>{number}</BANKACCTFROM>{body}</STMTRS></OFX>"
    ).encode()


def upload(browser: TestClient, *files: tuple[str, bytes], **answers: str) -> str:
    response = browser.post("/import", files=[("files", file) for file in files], data=answers)
    assert response.status_code == 200
    return response.text


def answer(browser: TestClient, page: str, **answers: str) -> str:
    """Send the form with the questions back, as the browser does, with the user's answers."""
    hidden = re.findall(r'type="hidden" name="(\w+)" value="([^"]*)"', page)
    # Browsers send this form as multipart, where long fields have their own limit.
    parts = [(name, (None, unescape(value))) for name, value in hidden]
    parts += [(name, (None, value)) for name, value in answers.items()]
    response = browser.post("/import", files=parts)
    assert response.status_code == 200
    return response.text


def count(database: sqlite3.Connection) -> int:
    return int(database.execute("SELECT count(*) FROM transactions").fetchone()[0])


def test_asks_for_the_account_once_and_then_remembers(
    browser: TestClient, database: sqlite3.Connection
) -> None:
    first = ofx(("20260105", "-5.00", "TESCO"))

    page = upload(browser, ("a <b>.ofx", first))
    assert "Which account" in page and "a &lt;b&gt;.ofx" in page and count(database) == 0
    assert "1 added" in answer(browser, page, new_account_1="Joint", currency_1="gbp")

    more = ofx(("20260105", "-5.00", "TESCO"), ("20260106", "-7.00", "Mystery"))
    page = upload(browser, ("b.ofx", more))
    assert "Joint: <strong>1 added</strong>, 1 already there" in page
    assert "1 transaction to sort" in page


def test_one_bad_file_does_not_stop_the_others(
    browser: TestClient, database: sqlite3.Connection
) -> None:
    good = ofx(("20260105", "-5.00", "TESCO"))

    page = upload(browser, ("bad.pdf", b"%PDF-1.4 broken"), ("good.ofx", good), account="Bank")

    assert page.count("Not imported:") == 1 and "1 added" in page
    assert count(database) == 1


def test_questions_about_several_files_are_answered_together(
    browser: TestClient, database: sqlite3.Connection
) -> None:
    files = [
        (f"{number}.ofx", ofx(("20260105", "-5.00", "TESCO"), number=number)) for number in "123"
    ]
    page = upload(browser, *files)

    page = answer(browser, page, account_1="Bank", new_account_3="Joint")  # not the second

    assert page.count("1 added") == 2 and count(database) == 2
    assert page.count("Which account") == 1 and "2.ofx" in page
    assert "selected" not in page  # its number belongs to none of the known accounts
    assert "1 added" in answer(browser, page, account_1="Card")


def test_suggests_the_last_account_for_files_without_a_number(browser: TestClient) -> None:
    qif = "!Type:CCard\nD{day}/01/2026\nT-5.00\nPTESCO\n^\n"
    upload(browser, ("a.qif", qif.format(day="05").encode()), account="Card")

    page = upload(browser, ("b.qif", qif.format(day="06").encode()))

    assert '<option value="Card" selected>' in page


def test_similar_rows_and_new_numbers_need_an_answer(
    browser: TestClient, database: sqlite3.Connection, save: Save
) -> None:
    save(("2026-01-07", "-5.00", "TESCO"))
    page = upload(browser, ("a.ofx", ofx(("20260105", "-5.00", "TESCO"))), account="Bank")
    assert "Not imported yet" in page and count(database) == 1
    assert "1 similar skipped" in answer(browser, page, similar_1="skip")

    other = ofx(("20260201", "-9.00", "TESCO"), number="9999")
    page = upload(browser, ("b.ofx", other), account="Bank")
    assert "new number" in page and count(database) == 1
    assert "1 added" in answer(browser, page, new_number_1="yes")


def test_a_large_file_can_wait_for_an_answer(browser: TestClient) -> None:
    rows = [("20260105", f"-{number}.00", "TESCO " * 10) for number in range(1, 12000)]
    page = upload(browser, ("big.ofx", ofx(*rows)))

    assert "11999 added" in answer(browser, page, account_1="Bank")


def test_two_files_from_one_new_account_are_added_together(
    browser: TestClient, database: sqlite3.Connection
) -> None:
    january, february = ofx(("20260105", "-5.00", "TESCO")), ofx(("20260205", "-6.00", "TESCO"))
    page = upload(browser, ("jan.ofx", january), ("feb.ofx", february))

    page = answer(browser, page, new_account_1="Joint", new_account_2="Joint again")

    assert page.count("Joint: <strong>1 added") == 2
    assert "Joint again" not in [row[0] for row in database.execute("SELECT name FROM accounts")]


def test_nothing_is_saved_without_an_answer(
    browser: TestClient, database: sqlite3.Connection
) -> None:
    page = upload(browser, ("a.ofx", ofx(("20260105", "-5.00", "TESCO"))))

    assert "Which account" in answer(browser, page)

    assert count(database) == 0
    assert browser.post("/import").status_code == 400
