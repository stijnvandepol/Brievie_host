from django.utils.functional import Promise
from django.utils.translation import gettext_lazy as _

# Dutch (B1) reasons shown to the user; the code is what is stored and tested.
REASONS: dict[str, Promise] = {
    "label_invalid": _(
        "De naam van een back-up van vóór het bijwerken ziet eruit als pre-update-0.3.0, "
        "die van vóór het overnemen als pre-adopt-0.5.0."
    ),
    "update_backup_unavailable": _("De noodback-up voor het bijwerken kon niet worden klaargezet."),
    "not_configured": _("Er is nog geen back-up ingesteld."),
    "backup_running": _("Er loopt al een back-up. Wacht tot die klaar is."),
    "destination_conflict": _(
        "Je kunt maar één bestemming instellen: een map of een adres. Haal er één weg."
    ),
    "destination_not_writable": _(
        "De back-updienst kan niet schrijven op deze bestemming. "
        "Kijk in SELFHOST.md hoe je de schijf klaarzet."
    ),
    # 0.9.3: names the folder (a fixed path, never one the user typed) and the way on. Like
    # every reason it fits `BackupRun.reason` (300 characters) in Dutch and in English.
    # 0.9.9: first the disk that is not connected (Synology test of 0.9.8, K2); `backup_init`
    # only for a new disk, with --new-disk.
    "destination_not_ready": _(
        "De back-upmap /backup is niet klaar. Misschien is de back-upschijf niet aangesloten: "
        "sluit die aan, dan gaat het weer vanzelf. Alleen voor een nieuwe, lege schijf typ je "
        "docker compose exec brievie brievie-manage backup_init --new-disk."
    ),
    # 0.9.9: `backup_init` on an empty or unprepared folder after an earlier destination.
    "destination_prepared_before": _(
        "Hier was al eerder een back-upschijf klaargezet. Sluit eerst die schijf aan: dan is er "
        "niets te doen. Is dit echt een nieuwe, lege schijf? Typ dan docker compose exec "
        "brievie brievie-manage backup_init --new-disk."
    ),
    "same_disk": _("De back-up staat op dezelfde schijf als de gegevens. Kies een andere schijf."),
    "already_initialised": _("Op deze bestemming staat al een back-up."),
    "repository_has_credentials": _(
        "Het adres van de back-up bevat een gebruikersnaam of wachtwoord. Haal die eruit."
    ),
    "repository_unsupported": _("Dit soort bestemming wordt niet ondersteund."),
    "repository_missing": _("Op de bestemming is geen back-up gevonden."),
    "wrong_password": _("Het wachtwoord van de back-up klopt niet."),
    "repository_locked": _("De back-up is vergrendeld door een ander proces."),
    "destination_unreachable": _("De bestemming van de back-up is niet bereikbaar."),
    "destination_full": _("Er is geen ruimte meer op de bestemming van de back-up."),
    "files_incomplete": _(
        "De back-up is gemaakt, maar is niet compleet: "
        "een of meer bestanden konden niet worden gelezen."
    ),
    "dump_failed": _("De database kon niet worden veiliggesteld."),
    "backup_role_missing": _(
        "De back-upgebruiker van de database ontbreekt of heeft te weinig rechten."
    ),
    "pg_client_too_old": _("De PostgreSQL-programma's zijn ouder dan de database."),
    "no_backup_password": _("Er is geen wachtwoord voor de back-up ingesteld."),
    "busy": _("Er is al een back-up of herstel bezig."),
    "env_copy_has_secret": _("De kopie van de instellingen bevat een geheim."),
    "manifest_unreadable": _("De inhoudsopgave van de back-up kon niet worden gelezen."),
    "newer_backup": _("Deze back-up komt van een nieuwere versie van Brievie."),
    "run_not_found": _(
        "Deze back-up is niet gevonden. Typ docker compose run --rm brievie manage "
        "backup_status --list (met Brievie gestopt) of docker compose exec brievie "
        "brievie-manage backup_status --list (als Brievie draait) om te zien welke "
        "back-ups er zijn."
    ),
    "wrong_master_key": _("De hoofdsleutel hoort niet bij deze back-up."),
    "master_key_unverified": _(
        "Deze back-up heeft een apart wachtwoord en nog geen werkruimtes, dus Brievie kan "
        "niet controleren of de hoofdsleutel klopt."
    ),
    "restore_failed": _("Het herstel is niet gelukt."),
    "backup_folder_unwritable": _(
        "De naam van de back-upmap bevat een aanhalingsteken of een regeleinde. "
        "Kies een map met een gewone naam."
    ),
    "master_key_malformed": _(
        "De hoofdsleutel moet 64 tekens hebben: cijfers en de letters a tot en met f."
    ),
    "backup_password_unwritable": _(
        "Het aparte wachtwoord van de back-up bevat een aanhalingsteken of een regeleinde. "
        "Zo'n wachtwoord past niet in de instellingen."
    ),
    "hostname_unusable": _(
        "De servernaam in BRIEVIE_HOSTNAME is niet bruikbaar: haal regeleindes en andere "
        "stuurtekens weg, en houd hem korter dan 254 tekens."
    ),
    "documents_incomplete": _(
        "Het terugzetten van de documenten is afgebroken, dus de documenten zijn nu niet "
        "compleet. Voer deze stap gewoon opnieuw uit."
    ),
    "unsafe_path": _(
        "Brievie weigert deze map te wissen of te overschrijven, omdat dat niet veilig is."
    ),
    "directory_not_allowed": _(
        "Brievie wist en herstelt alleen in de vaste mappen /data/documents, "
        "/data/authority en /data/backup-config. Deze map hoort daar niet bij."
    ),
    "out_dir_not_empty": _(
        "In de map voor het herstel staan al bestanden. Kies een nieuwe of lege map."
    ),
    "restore_target_unsafe": _(
        "In een map waar het herstel bestanden terugzet, staat een snelkoppeling of een "
        "ander bijzonder bestand. Brievie zet daar niets overheen. Herstel met --replace, "
        "dan worden de mappen eerst leeggemaakt."
    ),
    "caddy_not_ready": _(
        "De opslag van Caddy is niet gekoppeld, dus het certificaat kan niet worden "
        "teruggezet. Voer deze stap uit met docker compose run --rm brievie restore_install."
    ),
    "clock_skew": _(
        "De klok van de server of van een back-up klopt niet; er wordt niets opgeruimd."
    ),
    "retention_incomplete": _(
        "De back-up is gemaakt, maar niet alle oude back-ups konden worden opgeruimd."
    ),
    "env_copy_missing": _(
        "De kopie van de instellingen ontbreekt, dus deze back-up zou niet terug te zetten "
        "zijn. Start Brievie opnieuw met docker compose up -d."
    ),
    "not_in_container": _(
        "Deze opdracht wist of overschrijft gegevens en werkt alleen in de container van "
        "Brievie. Typ docker compose run --rm brievie manage <opdracht> "
        "(docs/SELFHOST.md, sectie 24)."
    ),
    "interrupted_by_restore": _("Afgebroken door herstel."),
    "abandoned": _("De vorige back-up is afgebroken. Er is een nieuwe gestart."),
    "internal_error": _("Er ging iets mis. Probeer het later opnieuw."),
    "restic_failed": _("Het back-upprogramma gaf een fout."),
}


class BackupError(Exception):
    """A back-up or restore step failed for a known reason.

    Carries only the code: never a path, password or command output.
    """

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code

    @property
    def message(self) -> str:
        return str(REASONS[self.code])
