"""Django's password rules with their sentences in Dutch.

Django's Dutch catalogue lags behind Django itself: the minimum length message changed
its msgid in Django 6 and reached users in English, and the similarity message says
"de email". These subclasses keep Django's checks and give each one its own Dutch
sentence through gettext, so no rule depends on that catalogue. Configured in
`AUTH_PASSWORD_VALIDATORS`; tests/test_accounts_passwords.py fails for any other.

`GuessablePasswordValidator` is Brievie's own: Django's list of common passwords is
English and checks the whole password, so "wachtwoord12" passed (browser test of 0.9.8,
B2).
"""

import string

from django.contrib.auth import password_validation
from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _


class MinimumLengthValidator(password_validation.MinimumLengthValidator):
    def get_error_message(self) -> str:
        return _("Dit wachtwoord is te kort. Gebruik minstens %(min)d tekens.") % {
            "min": self.min_length
        }

    def get_help_text(self) -> str:
        return _("Gebruik minstens %(min)d tekens.") % {"min": self.min_length}


class UserAttributeSimilarityValidator(password_validation.UserAttributeSimilarityValidator):
    # The user's own fields (Django's defaults name fields this user model lacks).
    def __init__(
        self, user_attributes: tuple[str, ...] = ("name", "email"), max_similarity: float = 0.7
    ) -> None:
        super().__init__(user_attributes=user_attributes, max_similarity=max_similarity)

    def get_error_message(self) -> str:
        return _("Dit wachtwoord lijkt te veel op je naam of e-mailadres.")

    def get_help_text(self) -> str:
        return _("Het wachtwoord mag niet te veel op je naam of e-mailadres lijken.")


class CommonPasswordValidator(password_validation.CommonPasswordValidator):
    def get_error_message(self) -> str:
        return _("Dit wachtwoord is te algemeen. Kies een ander.")

    def get_help_text(self) -> str:
        return _("Kies geen wachtwoord dat veel mensen gebruiken.")


class NumericPasswordValidator(password_validation.NumericPasswordValidator):
    def get_error_message(self) -> str:
        return _("Dit wachtwoord bevat alleen cijfers. Gebruik ook letters.")

    def get_help_text(self) -> str:
        return _("Gebruik niet alleen cijfers.")


# Dutch words (and a few keyboard rows) that people often take as a password. Small on
# purpose: Django's own list holds the international ones. Lowercase, without digits.
DUTCH_COMMON = frozenset(
    {
        "wachtwoord",
        "wachtwoordje",
        "paswoord",
        "paswoordje",
        "welkom",
        "welkomthuis",
        "geheim",
        "geheimpje",
        "inloggen",
        "beheerder",
        "gebruiker",
        "brievie",
        "hallo",
        "hallohallo",
        "liefde",
        "schatje",
        "ikhouvanjou",
        "voetbal",
        "ajax",
        "feyenoord",
        "nederland",
        "holland",
        "amsterdam",
        "rotterdam",
        "utrecht",
        "zomer",
        "winter",
        "lente",
        "herfst",
        "postbus",
        "brieven",
        "azerty",
        "qwerty",
        "qwertyuiop",
        "asdfgh",
        "asdfghjkl",
        "zxcvbn",
        "abcdef",
        "abcdefgh",
    }
)
# What people put around a word: digits, signs and spaces ("Wachtwoord2026!").
_AROUND = string.digits + string.punctuation + " "


def _repeats(text: str) -> bool:
    """Whether `text` is one to four characters over and over ("aaaa", "abcabc")."""
    return any(
        len(text) > size and len(text) % size == 0 and text == text[:size] * (len(text) // size)
        for size in range(1, 5)
    )


class GuessablePasswordValidator:
    """A common word with only digits or signs around it ("wachtwoord12", "Welkom2026!"),
    in Django's list or `DUTCH_COMMON`, or a few characters repeated. Only the ends are
    stripped: a sentence that holds such a word ("paard wachtwoord nietje") is fine."""

    def __init__(self) -> None:
        self._common = password_validation.CommonPasswordValidator().passwords

    def validate(self, password: str, user: object = None) -> None:
        lowered = password.lower().strip()
        core = lowered.strip(_AROUND)
        if core in DUTCH_COMMON or core in self._common or _repeats(lowered) or _repeats(core):
            raise ValidationError(self.get_error_message(), code="password_too_guessable")

    def get_error_message(self) -> str:
        return _("Dit wachtwoord is te makkelijk te raden. Kies een ander.")

    def get_help_text(self) -> str:
        return _("Kies geen bekend woord met alleen cijfers of tekens ervoor of erachter.")
