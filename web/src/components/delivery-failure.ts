import { t } from "@lingui/core/macro";

/** Why a delivery or a test failed, from the courier's code. */
export function failureText(code: string): string {
  switch (code) {
    case "unreachable":
      return t`Het adres is niet te bereiken.`;
    case "refused_address":
    case "address_refused":
      return t`Het adres wijst naar een plek die Brievie niet mag gebruiken.`;
    case "own_addresses_unknown":
      return t`Brievie kon niet nagaan of het adres naar Brievie zelf wijst. Daarom is niets verstuurd. Vraag de serverbeheerder om het logboek van de dienst courier.`;
    case "redirected":
      return t`Het adres stuurt door naar een ander adres. Brievie volgt dat niet.`;
    case "timeout":
      return t`Het adres gaf niet op tijd antwoord.`;
    case "tls_failed":
      return t`Het certificaat van het adres klopt niet.`;
    case "unauthorized":
    case "forbidden":
      return t`Het adres weigert Brievie. Controleer het geheim of de toegang.`;
    case "server_error":
      return t`Het adres gaf een fout.`;
    case "rate_limited":
      return t`Het adres vraagt om rustiger te sturen.`;
    case "too_large":
      return t`Het bericht is te groot voor het adres.`;
    case "rejected":
      return t`Het adres nam het bericht niet aan.`;
    case "secret_missing":
      return t`Het geheim ontbreekt. Maak een nieuw geheim.`;
    case "paperless_forbidden":
      return t`Paperless staat Brievie dit niet toe. Geef de gebruiker van de API-sleutel meer rechten in Paperless.`;
    case "paperless_duplicate":
      return t`Paperless heeft deze brief al.`;
    case "paperless_consume_failed":
      return t`Paperless kon het bestand niet verwerken.`;
    case "paperless_unexpected":
      return t`Paperless gaf een antwoord dat Brievie niet begrijpt.`;
    case "paperless_unconfirmed":
      return t`Verstuurd, maar Brievie vraagt Paperless niet meer of het gelukt is.`;
    case "file_unreadable":
      return t`Brievie kon het bestand van de brief niet lezen.`;
    case "queue_full":
      return t`Er wachten te veel brieven. Brievie stuurt nieuwe pas als de rij korter is.`;
    case "no_longer_allowed":
      return t`Er is geen toestemming meer voor dit adres.`;
    case "integration_paused":
    case "owner_not_admin":
      return t`De koppeling is gestopt: wie hem maakte is geen beheerder meer.`;
    default:
      return t`Versturen lukte niet.`;
  }
}
