from __future__ import annotations

import pytest

from app.parsing import detect_materials, parse_single_line, slugify


def test_parse_single_item_variants() -> None:
    p1 = parse_single_line("Колье из агата 35.000 тг")
    assert p1.title == "Колье из агата"
    assert p1.price == 35000
    assert p1.category == "Necklaces"
    assert p1.preorder is False
    assert "Натуральный агат" in p1.materials

    p2 = parse_single_line("Серьги с бирюзой 12 000")
    assert p2.title == "Серьги с бирюзой"
    assert p2.price == 12000
    assert p2.category == "Earrings"

    p3 = parse_single_line("Браслет из жемчуга 18000 тг (под заказ)")
    assert p3.title == "Браслет из жемчуга (под заказ)"
    assert p3.price == 18000
    assert p3.category == "Bracelets"
    assert p3.preorder is True

    p4 = parse_single_line("коле из малахита под заказ 24.500 ₸")
    assert p4.title == "Колье из малахита (под заказ)"
    assert p4.price == 24500
    assert p4.category == "Necklaces"
    assert p4.preorder is True

    p5 = parse_single_line("Кольцо с аметистом 15000 тенге")
    assert p5.category == "Rings"
    assert p5.price == 15000


def test_parse_set_with_element_prices() -> None:
    parsed = parse_single_line("Колье из агата 25.000 тг, браслет 10.000 тг, серьги 8.000 тг")
    assert parsed.category == "Sets"
    assert parsed.price == 43000
    assert parsed.elements == [
        ("Колье из агата", 25000),
        ("Браслет", 10000),
        ("Серьги", 8000),
    ]
    assert parsed.title == "Колье из агата, браслет, серьги"

    parsed2 = parse_single_line("Колье из жемчуга 30.000 тг. Серьги 12.000 тг (под заказ)")
    assert parsed2.category == "Sets"
    assert parsed2.price == 42000
    assert parsed2.preorder is True
    assert "(под заказ)" in parsed2.title


def test_parse_invalid_inputs() -> None:
    with pytest.raises(ValueError):
        parse_single_line("")
    with pytest.raises(ValueError):
        parse_single_line("Колье из агата без цены")


def test_slugify_and_materials() -> None:
    assert slugify("Колье из барочного жемчуга (под заказ)") == "kole-iz-barochnogo-zhemchuga-pod-zakaz"
    mats = detect_materials("Чокер из розового кварца и граната с позолотой")
    assert "Розовый кварц" in mats
    assert "Натуральный гранат" in mats
    assert "Позолота" in mats
