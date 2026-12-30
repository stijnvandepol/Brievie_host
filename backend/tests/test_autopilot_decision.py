"""The pure decision to confirm a letter on its own: one test per guard rail."""

import copy
import re
import sys
from collections.abc import Callable
from datetime import date

import pytest

from apps.documents.models import Document
from apps.documents.schemas import ConfirmIn
from apps.pipeline.autopilot import _dates_ahead, _readings, decide_confirmation, mentions_term
from apps.pipeline.schema import ExtractionPayload
from apps.pipeline.validation import validate
from apps.tasks.models import Task

TODAY = date(2026, 11, 14)
TEXT = (
    "Belastingdienst\nDatum 3 november 2026\n"
    "Uw aanslag is vastgesteld. U moet betalen vóór 1 december 2026."
)
BASE: dict[str, object] = {
    "afzender": {"naam": "Belastingdienst", "bron": "Belastingdienst", "zekerheid": 0.95},
    "documenttype": "aanslag",
    "dagtekening": {"waarde": "2026-11-03", "bron": "Datum 3 november 2026", "zekerheid": 0.95},
    "samenvatting_b1": "Je moet de aanslag betalen.",
    "acties": [
        {
            "type": "betalen",
            "omschrijving": "Betaal de aanslag",
            "deadline": {
                "waarde": "2026-12-01",
                "bron": "vóór 1 december 2026",
                "zekerheid": 0.95,
            },
        }
    ],
    "factuur": None,
}
NO_DEADLINE = {"waarde": None, "bron": None, "zekerheid": 0.0}


Change = Callable[[dict[str, object]], None]


def build(change: Change | None = None, *, text: str = TEXT) -> ConfirmIn | None:
    """Decide on the baseline after `change(raw)` altered a copy of it."""
    raw = copy.deepcopy(BASE)
    if change is not None:
        change(raw)
    payload = ExtractionPayload.model_validate(raw)
    values = validate(payload, text, today=TODAY)
    return decide_confirmation(payload=payload, values=values, text=text, today=TODAY)


def action(raw: dict[str, object], index: int = 0) -> dict[str, object]:
    actions = raw["acties"]
    assert isinstance(actions, list)
    found = actions[index]
    assert isinstance(found, dict)
    return found


def deadline_of(raw: dict[str, object]) -> dict[str, object]:
    found = action(raw)["deadline"]
    assert isinstance(found, dict)
    return found


def set_(key: str, value: object) -> Change:
    def change(raw: dict[str, object]) -> None:
        raw[key] = value

    return change


HEAD = "Belastingdienst\nDatum 3 november 2026\n"
# A letter that prints the day of the task without any word of a term.
BOOKED = HEAD + "Wij schrijven het bedrag af op 1 december 2026.\n"


def _no_actions(raw: dict[str, object]) -> None:
    raw["acties"] = []


def _undated(raw: dict[str, object]) -> None:
    action(raw)["deadline"] = dict(NO_DEADLINE)


def _second_undated(raw: dict[str, object]) -> None:
    """For `BOOKED`: the payment on 1 December, and a task without a date. The strictest
    term rail holds then (any sign of a term counts), and the hard rule does not stop it."""
    deadline_of(raw).update(bron="1 december 2026")
    second = {
        "type": "reageren",
        "omschrijving": "Stuur het formulier terug",
        "deadline": dict(NO_DEADLINE),
    }
    raw["acties"] = [action(raw), second]


def test_the_baseline_confirms_with_what_the_letter_says() -> None:
    data = build()

    assert data is not None
    assert (data.sender, data.document_type, data.letter_date) == (
        "Belastingdienst",
        Document.Type.ASSESSMENT,
        date(2026, 11, 3),
    )
    assert (data.summary, data.summary_by_ai, data.sets_organisation) == (
        "Je moet de aanslag betalen.",
        True,
        False,
    )
    (task,) = data.tasks
    assert (task.type, task.description, task.deadline) == (
        Task.Type.PAY,
        "Betaal de aanslag",
        date(2026, 12, 1),
    )
    assert (task.deadline_source, task.deadline_quote) == ("in_document", "vóór 1 december 2026")


@pytest.mark.parametrize("summary", ["", " "])
def test_a_missing_summary_is_not_by_the_ai(summary: str) -> None:
    data = build(set_("samenvatting_b1", summary))
    assert data is not None
    assert (data.summary.strip(), data.summary_by_ai) == ("", False)


def test_a_missing_sender_stays_a_proposal() -> None:
    assert build(set_("afzender", {"naam": None, "bron": None, "zekerheid": 0.0})) is None


def test_a_sender_just_under_the_threshold_stays_a_proposal() -> None:
    sender = {"naam": "Belastingdienst", "bron": "Belastingdienst", "zekerheid": 0.849}
    assert build(set_("afzender", sender)) is None


def test_a_sender_at_the_threshold_is_enough() -> None:
    sender = {"naam": "Belastingdienst", "bron": "Belastingdienst", "zekerheid": 0.85}
    assert build(set_("afzender", sender)) is not None


def test_a_sender_that_is_not_in_the_letter_stays_a_proposal() -> None:
    sender = {"naam": "Gemeente Utrecht", "bron": "Gemeente Utrecht", "zekerheid": 0.99}
    assert build(set_("afzender", sender)) is None


def test_a_missing_letter_date_stays_a_proposal() -> None:
    assert build(set_("dagtekening", {"waarde": None, "bron": None, "zekerheid": 0.0})) is None


def test_a_letter_date_just_under_the_threshold_stays_a_proposal() -> None:
    dated = {"waarde": "2026-11-03", "bron": "Datum 3 november 2026", "zekerheid": 0.849}
    assert build(set_("dagtekening", dated)) is None


def test_a_letter_date_whose_quote_has_no_day_stays_a_proposal() -> None:
    # The real validation gives it confidence 0: "november 2026" does not say the 3rd.
    text = TEXT.replace("Datum 3 november 2026", "Datum november 2026")
    dated = {"waarde": "2026-11-03", "bron": "Datum november 2026", "zekerheid": 0.99}

    assert build(set_("dagtekening", dated), text=text) is None


def test_an_unknown_document_type_word_stays_a_proposal() -> None:
    assert build(set_("documenttype", "zomaar iets")) is None


def test_a_document_type_is_read_without_case_or_spaces() -> None:
    assert build(set_("documenttype", " Aanslag ")) is not None


def test_an_unknown_action_type_word_stays_a_proposal() -> None:
    assert build(lambda raw: action(raw).update(type="doneren")) is None


def test_a_blank_description_stays_a_proposal() -> None:
    assert build(lambda raw: action(raw).update(omschrijving="   ")) is None


def test_twenty_actions_pass_and_twenty_one_do_not() -> None:
    def many(count: int) -> Change:
        def change(raw: dict[str, object]) -> None:
            raw["acties"] = [copy.deepcopy(action(raw)) for _ in range(count)]

        return change

    assert build(many(20)) is not None
    assert build(many(21)) is None


def test_a_deadline_that_is_not_in_the_letter_stays_a_proposal() -> None:
    assert build(lambda raw: deadline_of(raw).update(bron="vóór 2 december 2026")) is None


def test_a_deadline_just_under_the_threshold_stays_a_proposal() -> None:
    assert build(lambda raw: deadline_of(raw).update(zekerheid=0.849)) is None


def test_a_deadline_in_the_past_stays_a_proposal() -> None:
    text = TEXT.replace("1 december 2026", "13 november 2026")

    def change(raw: dict[str, object]) -> None:
        deadline_of(raw).update(waarde="2026-11-13", bron="vóór 13 november 2026")

    assert build(change, text=text) is None


def test_a_deadline_today_is_still_fine() -> None:
    text = TEXT.replace("1 december 2026", "14 november 2026")

    def change(raw: dict[str, object]) -> None:
        deadline_of(raw).update(waarde="2026-11-14", bron="vóór 14 november 2026")

    assert build(change, text=text) is not None


def test_a_deadline_before_the_letter_date_stays_a_proposal() -> None:
    text = TEXT.replace("Datum 3 november 2026", "Datum 20 november 2026").replace(
        "1 december 2026", "18 november 2026"
    )

    def change(raw: dict[str, object]) -> None:
        raw["dagtekening"] = {
            "waarde": "2026-11-20",
            "bron": "Datum 20 november 2026",
            "zekerheid": 0.95,
        }
        deadline_of(raw).update(waarde="2026-11-18", bron="vóór 18 november 2026")

    # The letter date is "tomorrow" at most 30 days ahead, so it is plausible.
    assert build(change, text=text) is None


def test_a_deadline_value_that_does_not_parse_stays_a_proposal() -> None:
    assert build(lambda raw: deadline_of(raw).update(waarde="1 december")) is None


def test_a_letter_whose_only_action_has_no_deadline_stays_a_proposal() -> None:
    # The hard rule (2026-12-30): not one task has a date, and the letter names no term.
    def change(raw: dict[str, object]) -> None:
        action(raw)["deadline"] = dict(NO_DEADLINE)

    text = "Belastingdienst\nDatum 3 november 2026\nUw aanslag is vastgesteld."
    assert build(change, text=text) is None


def test_two_actions_without_a_deadline_stay_a_proposal() -> None:
    def change(raw: dict[str, object]) -> None:
        action(raw)["deadline"] = dict(NO_DEADLINE)
        raw["acties"] = [action(raw), copy.deepcopy(action(raw))]

    text = "Belastingdienst\nDatum 3 november 2026\nUw aanslag is vastgesteld."
    assert build(change, text=text) is None


def test_an_action_without_a_deadline_beside_a_dated_one_is_confirmed_as_manual() -> None:
    data = build(_second_undated, text=BOOKED)

    assert data is not None
    dated, undated = data.tasks
    assert (dated.deadline, dated.deadline_source) == (date(2026, 12, 1), "in_document")
    assert (undated.deadline, undated.deadline_source, undated.deadline_quote) == (
        None,
        "manual",
        "",
    )


def test_an_action_without_a_deadline_while_the_letter_names_a_term_stays_a_proposal() -> None:
    # Beside a dated task: the letter confirms without its last sentence (the test above).
    assert build(_second_undated, text=BOOKED + "Betaal binnen 14 dagen na dagtekening.") is None


def test_zero_actions_stay_a_proposal_when_the_letter_names_a_term() -> None:
    # A letter can say "no actions" and still hold a real term further on: a person looks.
    # The hard rule decides this one now (no dated task); the term rail has its own cases.
    text = (
        "Belastingdienst\nDatum 3 november 2026\nDeze brief is alleen ter informatie. "
        "Tegen dit besluit kunt u binnen zes weken bezwaar maken."
    )
    assert build(set_("acties", []), text=text) is None


def test_zero_actions_stay_a_proposal_when_the_letter_names_no_term() -> None:
    # The hard rule (2026-12-30): without a task with a date a person looks, always.
    text = "Belastingdienst\nDatum 3 november 2026\nDeze brief is alleen ter informatie."
    assert build(set_("acties", []), text=text) is None


def test_every_action_with_a_deadline_passes_while_the_letter_names_a_term() -> None:
    def change(raw: dict[str, object]) -> None:
        second = copy.deepcopy(action(raw))
        second.update(type="reageren", omschrijving="Stuur het formulier terug")
        raw["acties"] = [action(raw), second]

    assert build(change) is not None


def test_one_action_without_a_deadline_among_dated_ones_stays_a_proposal() -> None:
    def change(raw: dict[str, object]) -> None:
        second = {
            "type": "reageren",
            "omschrijving": "Stuur het formulier terug",
            "deadline": dict(NO_DEADLINE),
        }
        raw["acties"] = [action(raw), second]

    assert build(change) is None


@pytest.mark.parametrize(
    "phrase",
    [
        "binnen 14 dagen",
        "Binnen twee weken",
        "binnen 3 werkdagen betalen",
        "binnen eenentwintig dagen",
        "binnen dertig dagen",
        "binnen 1 maand",
        "uiterlijk 1 december 2026",
        "Uiterlijk vrijdag",
        "vóór 01-12-2026",
        "voor 1 december",
        "voor 2026-12-01",
        "voor 1/12/2026",
        "de vervaldatum",
        "betaaltermijn van de factuur",
        "de termijn is verstreken",
        "DEADLINE",
        "ten laatste op vrijdag",
        "binnen één week",
        "binnen eén week",
        "binnen 1 week",
        "binnen 14 kalenderdagen",
        "binnen een jaar",
        "binnen veertig dagen",
        "binnen zes weken na dagtekening",
        "binnen tweeëndertig dagen",
        "niet later dan 1 december 2026",
        "tot en met 1 december",
        "t/m 1 december",
        "vóór: 01-12-2026",
        "Betalen vóór: 01-12-2026",
        "voor vrijdag 1 december",
        "voor: maandag 01-12-2026",
        "uiterste betaaldatum",
        "betaaldatum 01-12-2026",
        "30 dagen netto",
        "Betalingsconditie: 30 dagen netto",
        "veertien dagen na factuurdatum",
        "uiterlijk op 1 december",
        "vo\u0301o\u0301r 1 december",  # decomposed "vóór"
        "termijnbedrag",
        "binnen veertien (14) dagen",
        "binnen 14 (veertien) dagen",
        "binnen 2 (twee) weken",
        "zes (6) weken",
        "U kunt tot zes weken na de dagtekening bezwaar maken",
        "Bezwaar: 6 weken na verzending",
        "binnen 14dagen",
        "vóór de vervaldag",
        "op de vervaldag",
        "vóór 1-12",
        "betalen voor 01-12-26",
        "u heeft tot 1 december",
        "u heeft tot 1 december 2026",
        "within 14 days",
        "Within thirty days",
        "the due date",
        "no later than Friday",
        "before 1 December 2026",
        "before December 1, 2026",
        "binnen 14 uur",
        "binnen 48 uur",
        "binnen de 14 dagen",
        "binnen maximaal 14 dagen",
        "binnen uiterlijk veertien (14) dagen",
        "binnen een periode van 3 weken",
        "binnen 10 tot 14 dagen",
        "binnen een half jaar",
        "binnen de maand",
        "over 14 dagen",
        "over twee weken",
        "zes weken de tijd",
        "u heeft nog twee maanden",
        "u krijgt 14 dagen",
        "14 dagen vanaf vandaag",
        "nog 14 dagen",
        "in de komende 14 dagen",
        "binnen 14 dgn",
        "voor aanstaande maandag",
        "tot 24 uur van tevoren",
        "voor eind december",
        "voor het einde van de maand",
        "per eind januari",
        "Betaal eind december",
        "Afspraakbevestiging",
        "de zittingen",
        "24 uur na ontvangst",
        "voor de 15e van de maand",
        "Betaal voor de 15e.",
        "op de eerste van de maand",
        "voor de 15e januari",
        "vóór januari",
        "vóór vrijdag",
        "donderdag om 10 uur",
        "per omgaande",
        "zo spoedig mogelijk",
        "z.s.m.",
        "per direct",
        "Neem dan direct contact op",
        "Betaal dit bedrag direct",
        "om 10.00 uur",
        "de zitting is op 14 januari",
        "de hoorzitting",
        "het spreekuur",
        "Uw afspraak",
        "U moet uw pas inleveren",
        "within 48 hours",
        "within the next 14 days",
        "you have six weeks",
        "by the end of December",
        "by 15 January",
        "by the 15th",
        "by Friday",
        "as soon as possible",
        "your appointment",
        "the hearing",
        "voor vrijdag",
        "tegen vrijdag",
        "dinsdagochtend",
        "zaterdag tussen 10 en 12",
        "maandag tussen 9 en 12 uur",
        "donderdag, 19.30 uur",
        "komende donderdag om tien uur",
        "woensdagmiddag om kwart over twee",
        "volgende week",
        "deze week nog",
        "U moet zich morgen melden",
        "Doe dit vandaag",
        "niet langer dan 14 dagen",
        "per ommegaande",
        "vóór of op vrijdag",
        "tussen nu en de zomer",
        "vòòr 15 januari",
        "bin-\nnen 14 dagen",
        "binnen 14 da-\r\n  gen",
        "due on Friday",
        "due upon receipt",
        "by next Friday",
        "by Jan 15",
        "by close of business",
        "on Tuesday at 10 am",
    ],
)
def test_mentions_term_finds_a_term(phrase: str) -> None:
    assert mentions_term(phrase) is True


@pytest.mark.parametrize(
    "phrase",
    [
        "voor u",
        "voor meer informatie",
        "binnenkort",
        "binnen de gemeente",
        "voor 5 personen",
        "tot ziens",
        "voor 2026 geldt",
        "30 dagen geleden",
        "voor 1.500 euro",
        "voor 12,50 euro",
        "tot slot",
        "before you",
        "",
        "voor de 2e keer",
        "op de 1e verdieping",
        "de factuur voor januari",
        "u betaalt per half jaar",
        "de vaste lasten",
        "zijn bezittingen",
        "één bezitting",
        "wij werken op afspraak",
        "u kunt direct terecht",
        "directeur",
        "om 12,50 euro",
        "looking forward to hearing from you",
        "3 maanden gratis",
        "goede morgen",
        "'s morgens",
        "maandag van 9 uur",
        "wij zijn op vrijdag gesloten",
    ],
)
def test_mentions_term_ignores_ordinary_words(phrase: str) -> None:
    assert mentions_term(phrase) is False


def _pays_15_january(raw: dict[str, object]) -> None:
    deadline_of(raw).update(waarde="2027-01-15", bron="uiterlijk 15 januari 2027")


# Sentences of the audit of 28 December 2026 and their neighbours. The AI found only the
# payment, or that and a task without a date: a confirm would lose the term. Every letter has
# a dated task, so the term is what stops it and not the hard rule.
@pytest.mark.parametrize(
    ("change", "sentence"),
    [
        (_second_undated, "U moet op 15 januari 2027 om 10.00 uur op het spreekuur zijn."),
        (_second_undated, "U heeft zes weken de tijd om te reageren op dit voorstel."),
        (_second_undated, "Stuur het formulier per omgaande terug."),
        (_second_undated, "Reageer binnen 48 uur."),
        (_second_undated, "Betaal binnen de 14 dagen."),
        (_second_undated, "Betaal binnen maximaal 14 dagen."),
        (_second_undated, "Over 14 dagen halen wij de container op."),
        (_second_undated, "De zitting is op 14 januari."),
        (_second_undated, "Betaal voor de 15e van de maand."),
        (_second_undated, "Betaal voor eind december."),
        (
            _pays_15_january,
            "Betaal uiterlijk 15 januari 2027. Stuur het formulier terug binnen 14 dagen.",
        ),
        # A day ahead without any word of a term, in every way a letter prints it.
        (_second_undated, "Wij verwachten u op 20 december 2026."),
        (_second_undated, "Wij verwachten u op 20 december."),
        (_second_undated, "Wij verwachten u op 20-12-2026."),
        (_second_undated, "Wij verwachten u op 20/12/26."),
        (_second_undated, "Wij verwachten u op 2026-12-20."),
        (_second_undated, "We expect you on December 20, 2026."),
        (_second_undated, "We expect you on 20th December 2026."),
        # A second term beside the payment of 1 December, with a day of its own.
        (None, "Betaal vóór 1 december 2026. Reageer uiterlijk op 15 december 2026."),
        (None, "Betaal vóór 1 december 2026. Reageer uiterlijk op 15 december."),
        (None, "Betaal vóór 1 december 2026. Reageer vóór 15-12."),
        (None, "Betaal vóór 1 december 2026. Reageer voor 2026-12-15."),
        (None, "Betaal vóór 1 december 2026. Please answer before December 15, 2026."),
        (None, "Betaal vóór 1 december 2026. De zitting is op 14 januari 2027."),
        (None, "Betaal vóór 1 december 2026. Reageer uiterlijk vrijdag."),
        (None, "Betaal vóór 1 december 2026. Stuur het formulier per omgaande terug."),
        # Between the term word and its day: a stop, a clock time, other small words.
        (None, "Betaal vóór 1 december 2026. Reageer uiterlijk a.s. vrijdag 18 december 2026."),
        (None, "Betaal vóór 1 december 2026. Uiterlijk vóór 10.00 uur op 15 december 2026."),
        (None, "Betaal vóór 1 december 2026. Reageer uiterlijk om 10 uur op 15 december."),
        (None, "Betaal vóór 1 december 2026. Reageer vóór of op 15 december."),
        (None, "Betaal vóór 1 december 2026. Reageer tussen nu en 15 december."),
        (None, "Betaal vóór 1 december 2026. Reageer vòòr 15 januari."),
        (None, "Betaal vóór 1 december 2026. Reageer uiter-\nlijk 15 januari."),
        (None, "Betaal vóór 1 december 2026. Your form is due on 15 January."),
        (None, "Betaal vóór 1 december 2026. Reply no later than 01/15/2027."),
        (None, "Betaal vóór 1 december 2026. Please reply by Jan 15."),
        (None, "Betaal vóór 1 december 2026. Please reply by 15 Oct 2027."),
        (None, "Betaal vóór 1 december 2026. Stuur het formulier voor vrijdag."),
        # A term that passed between the letter's date and today.
        (None, "Betaal vóór 1 december 2026. Reageer uiterlijk 10 november 2026."),
        (None, "Betaal vóór 1 december 2026. Reageer uiterlijk 10 november."),
        (None, "Betaal vóór 1 december 2026. Reageer vóór 10-11."),
        # A weekday and a day in a form that is not read as a date.
        (_second_undated, "Reageer vóór aanstaande vrijdag 18/12."),
        (_second_undated, "Please reply by Friday the 18th."),
        (None, "Betaal vóór 1 december 2026. Reageer vóór vrijdag 18-12."),
        (None, "Betaal vóór 1 december 2026. Reageer vóór volgende vrijdag 18 december 2026."),
        (None, "Betaal vóór 1 december 2026. Please reply by Friday, Dec 18."),
        (None, "Betaal vóór 1 december 2026. Please reply by Friday 18 December 2026."),
        (None, "Betaal vóór 1 december 2026. Reageer uiterlijk op 18-12."),
        (None, "Betaal vóór 1 december 2026. Reageer tot vrijdag 18-12."),
        (None, "Betaal vóór 1 december 2026. Reageer vóór vr. 18/12."),
        (None, "Betaal vóór 1 december 2026. Reageer niet later dan 18-12."),
        # A day that does not exist: a misread, not nothing.
        (None, "Betaal vóór 1 december 2026. Reageer vóór vrijdag 31 november."),
        (None, "Betaal vóór 1 december 2026. Reageer uiterlijk 31 november 2026."),
        (None, "Betaal vóór 1 december 2026. Reageer vóór 31-11."),
        # A count right behind a date.
        (None, "Factuur van 3.11.2026.14 dagen netto. Betaal vóór 1 december 2026."),
        # A hyphen that ends a line without breaking a word.
        (_second_undated, "Let op-\nbinnen 14 dagen reageren."),
        (_second_undated, "Let op-\nover 14 dagen sluiten wij af."),
        (_second_undated, "Let op-\nby Friday reply."),
        (None, "Betaal vóór 1 december 2026. Let op-\nvóór 18 december 2026 reageren."),
        # More that may stand between the term word and its day.
        (None, "Betaal vóór 1 december 2026. Reageer uiterlijk vr. 18 december 2026."),
        (None, "Betaal vóór 1 december 2026. Reageer vóór vr. 18 december 2026."),
        (None, "Betaal vóór 1 december 2026. Reageer uiterlijk 17:00 op 18 december 2026."),
        (None, "Betaal vóór 1 december 2026. Reageer uiterlijk 17.00 u op 18 december 2026."),
        (None, "Betaal vóór 1 december 2026. Reageer uiterlijk d.d. 18 december 2026."),
        # The letter's own date with the term word on the same line. A table on one line
        # cannot be told from it and waits too.
        (None, "Betaal vóór 1 december 2026. Reageer uiterlijk 3 november 2026."),
        (None, "Factuurdatum Vervaldatum 3 november 2026. Betaal vóór 1 december 2026."),
        # A letter that is no "i" or "s" in a month name.
        (None, "Betaal vóór 1 december 2026. Reageer uiterlijk 15 apr\u0131l 2027."),
        (_second_undated, "Wij verwachten u op 15 augu\u017ftus 2027."),
        (_second_undated, "Wij verwachten u op 15 APR\u0130L 2027."),
    ],
)
def test_a_term_that_is_no_task_keeps_the_letter_a_proposal(
    change: Change | None, sentence: str
) -> None:
    assert build(change, text=BOOKED + sentence) is None


@pytest.mark.parametrize(
    ("change", "sentence"),
    [
        (_second_undated, "Deze brief is alleen ter informatie. U hoeft niets te doen."),
        (_second_undated, "Dit is het antwoord op uw brief van 2 november."),
        (_second_undated, "Dit is het antwoord op uw brief van 2 november 2026."),
        (_second_undated, "Wij zijn verhuisd op 01-10-2026."),
        (_second_undated, "Datum: 14 november 2026"),
        (_second_undated, "Wij ontvangen graag uw rekeningnummer."),
        (None, "Betaal vóór 1 december 2026."),
        # The same day named more than once is one term.
        (None, "Betaal vóór 1 december 2026. Uiterste betaaldatum: 01-12-2026."),
        (None, "Betaal vóór 1 december 2026. Dus uiterlijk 1 december."),
        # Beside a task with its date, a day ahead that is no term does not stop it.
        (None, "Betaal vóór 1 december 2026. Per 1 januari 2027 wijzigt ons tarief."),
        # A term that has passed needs no task beside the one that runs.
        (None, "U kon tot 1 november 2026 reageren. Betaal vóór 1 december 2026."),
        # The letter's own date right after a term word, as in the heads of a table.
        (
            None,
            "Datum Vervaldatum\n3 november 2026 1 december 2026\nBetaal vóór 1 december 2026.",
        ),
        (None, "Betaal vóór 1 december 2026, dus uiterlijk dinsdag 1-12-2026."),
        (None, "Betaal vóór 1 december 2026, dus uiterlijk op 1-12."),
        # A range is no date.
        (None, "Betaal vóór 1 december 2026. De zaal is voor 12-14 personen."),
        # Opening hours.
        (_second_undated, "Donderdagavond langer open, ook zonder rij."),
        (_second_undated, "Donderdagavond zijn wij langer open."),
        (None, "Betaal vóór 1 december 2026. Open: maandag 9.00 uur tot 17.00 uur."),
        # A date without a year in a reference is never ahead, however long ago it was.
        (_second_undated, "Dit is het antwoord op uw aanvraag van 12 juni."),
        (_second_undated, "Dit is het antwoord op uw brief van 12 maart."),
        (_second_undated, "Bedankt voor uw schrijven van 5 mei en uw bericht van 6 mei."),
        # An appointment that has been, and the date of the letter itself.
        (None, "Datum: 14 november 2026. Afspraak: 2 november. Betaal vóór 1 december 2026."),
    ],
)
def test_a_letter_without_a_loose_term_still_confirms(change: Change | None, sentence: str) -> None:
    assert build(change, text=BOOKED + sentence) is not None


# The sentences of the attack on the term patterns (128, 2026-12-28) that no pattern reads:
# each names a term, and with the patterns alone each was confirmed without a dated task.
UNREAD_TERMS = (
    "Uw bezwaarschrift moet voor het verstrijken van zes weken bij ons binnen zijn.",
    "Betaalt u niet op tijd, dan wordt de boete na acht weken verhoogd.",
    "Het plan ligt zes weken ter inzage.",
    "Opzeggen kan nog tot het nieuwe jaar.",
    "Zeg voor de jaarwisseling op als u wilt overstappen.",
    "U krijgt een laatste kans van 14 dagen.",
    "Betaal nu.",
    "Wij verwachten uw betaling eerstdaags.",
    "Betaal b1nnen 14 dagen.",
    "Betaal binnen l4 dagen.",
    "Betaal binnen14 dagen.",
    "Wij komen op 15/1 bij u langs om beslag te leggen.",
    "Hoger beroep staat open gedurende drie maanden.",
    "De rechter ziet u donderdag de veertiende.",
    "Tijdstip: 09:45. Locatie: route 12.",
    "Afspr. 15-01 09:45 poli 3.",
    "Bel ons 24u van tevoren als u verhinderd bent.",
    "Lever het strookje voor de kerstvakantie in.",
    "Geef uw kind op voor het weekend.",
    "Bent u het niet eens? Laat het voor de ingangsdatum weten.",
    "Teken het contract en stuur het voor kerst terug.",
    "De opzegtijd is een maand.",
    "Wij horen dit graag binnen afzienbare tijd.",
    "Uw pas is geldig tot 01/2027. Vraag een nieuwe aan.",
    "Vul de vragen in voor januari 2027.",
    "Vul de vragen in in de loop van december.",
    "Net 30 days.",
    "Reageer op 15 januarl 2027.",
    "Reageer op 15-O1-2027.",
    "Reageer op 15januari 2027.",
    "Lever dit in op de vijftiende januari.",
    "Lever dit in op vijftien januari.",
    "Reageer binnen korte tijd.",
    "Reageer in januari.",
    "De reactietijd bedraagt 14 dagen.",
    "Reageer tijdig.",
)


@pytest.mark.parametrize("change", [_no_actions, _undated])
@pytest.mark.parametrize("sentence", UNREAD_TERMS)
def test_a_term_no_pattern_reads_never_confirms_without_a_dated_task(
    change: Change, sentence: str
) -> None:
    assert build(change, text=HEAD + sentence) is None


@pytest.mark.parametrize("change", [_no_actions, _undated])
@pytest.mark.parametrize(
    "sentence",
    [
        "Deze brief is alleen ter informatie. U hoeft niets te doen.",
        "Wij ontvangen graag uw rekeningnummer.",
        "Wij zijn verhuisd op 01-10-2026.",
    ],
)
def test_a_letter_without_a_dated_task_waits_also_when_it_names_no_term(
    change: Change, sentence: str
) -> None:
    # The cost of the hard rule that the owner accepted (2026-12-30).
    assert build(change, text=HEAD + sentence) is None


def test_a_term_on_the_day_the_letter_is_written_and_read_needs_a_task() -> None:
    def change(raw: dict[str, object]) -> None:
        raw["dagtekening"] = {
            "waarde": "2026-11-14",
            "bron": "Datum 14 november 2026",
            "zekerheid": 0.95,
        }

    letter = "Belastingdienst\nDatum 14 november 2026\nBetaal vóór 1 december 2026."
    assert build(change, text=letter) is not None
    assert build(change, text=letter + " Reageer uiterlijk 14 november 2026.") is None


def test_two_terms_with_a_day_need_a_task_for_each_day() -> None:
    text = HEAD + "Betaal vóór 1 december 2026. Reageer uiterlijk 15 december 2026."

    def second(day: str, quote: str) -> Change:
        def change(raw: dict[str, object]) -> None:
            other = copy.deepcopy(action(raw))
            other.update(type="reageren", omschrijving="Stuur het formulier terug")
            other["deadline"] = {"waarde": day, "bron": quote, "zekerheid": 0.95}
            raw["acties"] = [action(raw), other]

        return change

    assert build(second("2026-12-15", "uiterlijk 15 december 2026"), text=text) is not None
    # Two tasks, but both for the first day: the second term is still lost.
    assert build(second("2026-12-01", "vóór 1 december 2026"), text=text) is None


def test_no_letter_a_month_pattern_accepts_is_unknown_to_the_reader() -> None:
    # `re.IGNORECASE` takes some other letters for ASCII ones; a month name spelled with one
    # would be matched and then not found.
    everything = "".join(chr(n) for n in range(128, sys.maxunicode + 1) if not 0xD800 <= n < 0xE000)
    for letter in re.findall("[a-z]", everything, re.IGNORECASE):
        assert all(reading.isascii() for reading in _readings(letter)), hex(ord(letter))


INVOICE_TEXT = BOOKED + "Wij sturen u deze aanslag. Bedrag 10-11-2026 euro."


def pays_undated_answers_dated(raw: dict[str, object]) -> None:
    """For `INVOICE_TEXT`: a payment without a date beside another task on 1 December."""
    _second_undated(raw)
    action(raw).update(type="reageren", omschrijving="Stuur het formulier terug")
    action(raw, 1).update(type="betalen", omschrijving="Betaal de aanslag")


def with_invoice_due(raw: dict[str, object]) -> None:
    raw["factuur"] = {
        "nummer": None,
        # A day that has passed: a day ahead stops the letter by itself.
        "vervaldatum": "2026-11-10",
        "bedrag_incl": None,
        "bron": "Bedrag 10-11-2026 euro",
        "zekerheid": 0.95,
    }


def test_a_pay_action_without_a_deadline_confirms_when_the_letter_has_no_due_date() -> None:
    assert build(pays_undated_answers_dated, text=INVOICE_TEXT) is not None


def test_a_pay_action_without_a_deadline_stays_a_proposal_when_an_invoice_due_date_exists() -> None:
    def change(raw: dict[str, object]) -> None:
        pays_undated_answers_dated(raw)
        with_invoice_due(raw)

    assert build(change, text=INVOICE_TEXT) is None


def test_an_invoice_due_date_with_only_an_action_that_is_not_a_payment_stays_a_proposal() -> None:
    def answers(raw: dict[str, object]) -> None:
        deadline_of(raw).update(bron="1 december 2026")
        action(raw).update(type="reageren")

    def change(raw: dict[str, object]) -> None:
        answers(raw)
        with_invoice_due(raw)

    assert build(answers, text=INVOICE_TEXT) is not None
    assert build(change, text=INVOICE_TEXT) is None


def test_an_invoice_due_date_without_any_action_stays_a_proposal() -> None:
    # The hard rule decides this one now (no dated task); the invoice rail has its own cases.
    def change(raw: dict[str, object]) -> None:
        with_invoice_due(raw)
        raw["acties"] = []

    assert build(change, text=INVOICE_TEXT) is None


def test_an_invoice_due_date_with_a_dated_payment_and_a_dated_other_action_passes() -> None:
    def change(raw: dict[str, object]) -> None:
        with_invoice_due(raw)
        second = copy.deepcopy(action(raw))
        second.update(type="reageren", omschrijving="Stuur het formulier terug")
        raw["acties"] = [action(raw), second]

    assert build(change) is not None


def test_an_invoice_due_date_with_a_second_payment_without_a_deadline_stays_a_proposal() -> None:
    def pays_twice(raw: dict[str, object]) -> None:
        _second_undated(raw)
        action(raw, 1).update(type="betalen", omschrijving="Betaal de rente")

    def change(raw: dict[str, object]) -> None:
        pays_twice(raw)
        with_invoice_due(raw)

    assert build(pays_twice, text=INVOICE_TEXT) is not None
    assert build(change, text=INVOICE_TEXT) is None


def test_an_invoice_due_date_does_not_block_a_pay_action_that_has_a_deadline() -> None:
    def change(raw: dict[str, object]) -> None:
        with_invoice_due(raw)

    assert build(change) is not None


def test_an_invoice_due_date_of_zero_confidence_still_blocks() -> None:
    def change(raw: dict[str, object]) -> None:
        pays_undated_answers_dated(raw)
        with_invoice_due(raw)
        raw["factuur"]["bron"] = "staat er niet"  # type: ignore[index]

    assert build(change, text=INVOICE_TEXT) is None


def test_a_letter_dated_tomorrow_stays_a_proposal() -> None:
    text = TEXT.replace("Datum 3 november 2026", "Datum 15 november 2026")

    def change(raw: dict[str, object]) -> None:
        raw["dagtekening"] = {
            "waarde": "2026-11-15",
            "bron": "Datum 15 november 2026",
            "zekerheid": 0.95,
        }

    assert build(change, text=text) is None


def test_a_letter_dated_today_is_fine() -> None:
    text = TEXT.replace("Datum 3 november 2026", "Datum 14 november 2026")

    def change(raw: dict[str, object]) -> None:
        raw["dagtekening"] = {
            "waarde": "2026-11-14",
            "bron": "Datum 14 november 2026",
            "zekerheid": 0.95,
        }

    assert build(change, text=text) is not None


def test_a_sender_over_the_limit_stays_a_proposal() -> None:
    name = "B" * 201
    sender = {"naam": name, "bron": name, "zekerheid": 0.95}
    assert build(set_("afzender", sender), text=TEXT + "\n" + name) is None


def test_a_sender_at_the_limit_is_fine() -> None:
    name = "B" * 200
    sender = {"naam": name, "bron": name, "zekerheid": 0.95}
    assert build(set_("afzender", sender), text=TEXT + "\n" + name) is not None


def test_a_summary_over_the_limit_stays_a_proposal() -> None:
    assert build(set_("samenvatting_b1", "s" * 5001)) is None
    assert build(set_("samenvatting_b1", "s" * 5000)) is not None


def test_a_description_over_the_limit_stays_a_proposal() -> None:
    assert build(lambda raw: action(raw).update(omschrijving="d" * 501)) is None
    assert build(lambda raw: action(raw).update(omschrijving="d" * 500)) is not None


@pytest.mark.parametrize(
    "text",
    [
        "binnen " * 100_000,
        "1 " * 100_000,
        "1" * 200_000,
        "binnen 14" + " " * 200_000 + "x",
        "veertien (" * 50_000,
        "1 (1 (" * 50_000,
        "voor 1-" * 50_000,
        "within " * 100_000,
        "before 1 " * 50_000,
        "binnen de het een " * 15_000,
        "binnen de" + " " * 100_000 + "x",
        "10 tot 14 - " * 20_000,
        "over 14 " * 30_000,
        "u heeft nog dan nu " * 12_000,
        "voor het einde van de " * 12_000,
        "voor de 15e keer " * 12_000,
        "uiterlijk op " * 20_000,
        "donderdag om " * 20_000,
        "neem een twee drie vier " * 10_000,
        "zo spoedig " * 25_000,
        "om 10.00 " * 25_000,
        "within the next a " * 15_000,
        "by the end " * 25_000,
        "1 december " * 25_000,
        "1 december 20" * 20_000,
        "1-12-20" * 25_000,
        "december 1, " * 20_000,
        "uiterlijk a.s. a.s. a.s. 1-12-2027 " * 6_000,
        "uiterlijk 10.00 uur " * 10_000 + "1 december 2027",
        "vrijdag om vrijdag, " * 10_000,
        "komende op " * 20_000,
        "a-\n" * 70_000,
        "uiterlijk vr. vr. 17:00 d.d. 1-12-2027 " * 5_000,
        "donderdagavond zijn wij langer " * 6_000,
        "maandag 9.00 uur - " * 10_000,
        "t/m " * 40_000,
        "a-" + " " * 200_000 + "a",
        "uw brief van 12 juni " * 10_000,
        "uiterlijk " * 6 + "a" * 100_000,
    ],
)
def test_the_term_checks_stay_fast_on_long_text(text: str) -> None:
    import time

    started = time.monotonic()
    mentions_term(text)
    assert time.monotonic() - started < 1.0
    # The whole decision too, also the part that reads every printed date.
    long_letter = TEXT + "\n" + text[:100_000]
    started = time.monotonic()
    build(text=long_letter)
    _dates_ahead(long_letter, TODAY, date(2026, 11, 3))
    assert time.monotonic() - started < 2.0


def test_an_english_summary_changes_no_guard_rail() -> None:
    # summary_language "en": the summary and descriptions are English, the letter stays
    # Dutch. mentions_term and the deadline rules read the letter, never the summary.
    english = {"samenvatting_b1": "You have to pay the tax assessment."}

    def in_english(raw: dict[str, object]) -> None:
        raw.update(english)
        action(raw)["omschrijving"] = "Pay the tax assessment"

    def in_english_without_deadline(raw: dict[str, object]) -> None:
        in_english(raw)
        second = copy.deepcopy(action(raw))
        second.update(omschrijving="Return the form", deadline=dict(NO_DEADLINE))
        raw["acties"] = [action(raw), second]

    data = build(in_english)
    assert data is not None
    assert data.summary == "You have to pay the tax assessment."
    assert [task.description for task in data.tasks] == ["Pay the tax assessment"]
    # The Dutch letter names a term ("vóór 1 december"): a task without a date, no confirm.
    assert mentions_term(TEXT)
    assert build(in_english_without_deadline) is None


OBJECTION_TEXT = (
    "Gemeente Utrecht\nDatum 3 november 2026\nUw aanvraag is afgewezen.\n"
    "Bent u het niet eens met dit besluit? Dan kunt u binnen zes weken na de dagtekening\n"
    "van deze brief bezwaar maken."
)


def _decision(raw: dict[str, object]) -> None:
    raw["afzender"] = {"naam": "Gemeente Utrecht", "bron": "Gemeente Utrecht", "zekerheid": 0.95}
    raw["documenttype"] = "beschikking"
    raw["samenvatting_b1"] = "Je aanvraag is afgewezen."


@pytest.mark.parametrize(
    "actions",
    [
        [],
        [{"type": "bezwaar", "omschrijving": "Maak bezwaar", "deadline": NO_DEADLINE}],
    ],
)
def test_a_decision_with_an_objection_term_stays_a_proposal(
    actions: list[dict[str, object]],
) -> None:
    # The calculated objection term ("From letter to done" S 7) is only ever a proposal;
    # `decide_confirmation` refuses the letter, also beside a task with a date.
    booked = "\nWij schrijven de leges af op 1 december 2026."

    def dated(raw: dict[str, object]) -> None:
        _decision(raw)
        deadline_of(raw).update(bron="1 december 2026")

    def change(raw: dict[str, object]) -> None:
        dated(raw)
        raw["acties"] = [action(raw), *actions]

    assert build(dated, text=OBJECTION_TEXT.split("Bent u")[0] + booked) is not None
    assert build(change, text=OBJECTION_TEXT + booked) is None


def test_the_decision_never_carries_payment_details_or_a_rule() -> None:
    # The AI's payment details stay proposals for a person (S 8.2): the review the
    # autopilot builds has none of them, nor a calculated date.
    text = TEXT + "\nMaak over op NL91 ABNA 0417 1643 00 t.n.v. Belastingdienst."

    def change(raw: dict[str, object]) -> None:
        raw["factuur"] = {
            "nummer": None,
            "vervaldatum": None,
            "bedrag_incl": None,
            "bron": None,
            "zekerheid": 0.0,
            "iban": {"waarde": "NL91ABNA0417164300", "bron": "over op NL91 ABNA 0417 1643 00"},
            "begunstigde": {"waarde": "Belastingdienst", "bron": "t.n.v. Belastingdienst"},
            "betalingskenmerk": {"waarde": "", "bron": ""},
        }

    data = build(change, text=text)
    assert data is not None
    for task in data.tasks:
        assert (task.payee_name, task.iban, task.payment_reference, task.deadline_rule) == (
            "",
            "",
            "",
            "",
        )
        assert task.deadline_source != Task.DeadlineSource.CALCULATED
