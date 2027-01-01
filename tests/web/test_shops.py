import pytest

from app.web.shops import shop_name


@pytest.mark.parametrize(
    ("description", "name"),
    [
        ("TESCO STORE 1234 1234AB READING", "Tesco Store"),
        ("SQ *THE CORNER CAFE London GBR", "The Corner Cafe"),
        ("AMZNMKTPLACE*AB12CD34E AMAZON.CO.UK", "Amazon Marketplace"),
        ("AMAZON.CO.UK*AB12CD34E 866-216-1072", "Amazon"),
        ("EXAMPLE.COM EDINBURGH", "Example"),
        ("www.example.co.u", "Example"),
        ("Payment from example.com", "Payment from example.com"),
        ("TFL TRAVEL CHARGE TFL.GOV.UK/CP", "TFL Travel Charge"),
        ("1234 - EXAMPLE ROAD LONDON", "Example Road"),
        ("CO-OP LEEDS LEEDS", "Co-op Leeds"),
        ("Transport for London", "Transport for London"),
        ("London", "London"),
        ("FESTIVAL 2026 TICKETS", "Festival 2026 Tickets"),
        ("To Example PI", "To Example PI"),
        ("McDonald's", "McDonald's"),
        ("*", "*"),
        ("", ""),
    ],
)
def test_shop_names(description: str, name: str) -> None:
    assert shop_name(description) == name
