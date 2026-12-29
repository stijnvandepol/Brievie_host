# Glossary

Code, table and field names are English; the product speaks Dutch. This list fixes
the translation. Add a line before introducing a new domain term.

| Dutch (UI, spec) | English (code) |
|---|---|
| werkruimte | workspace |
| lid | member |
| meekijker | viewer |
| beheerder | admin |
| persoon | person |
| Mensen (de lijst van iedereen die post kan krijgen) | people (`listPeople`) |
| accountstatus: niet actief, uitgenodigd, actief, uitgeschakeld | account state: inactive, invited, active, deactivated |
| uitgeschakeld op; vorig account | deactivated_at; former_user |
| beheerd door | managed_by |
| toegang tot je post | post grant (`PostGrant`) |
| meekijken (niveau van een toegang) | level `see` |
| helpen (niveau van een toegang) | level `handle` |
| hulp | helper (`Membership.is_helper`) |
| vervanger | substitute |
| namens | on behalf of (`DocumentEvent.on_behalf_of`) |
| tweestapsverificatie | second factor (`SecondFactor`), two-step sign-in |
| herstelcode | recovery code (`RecoveryCode`) |
| authenticator-app | authenticator app (TOTP) |
| nieuwe telefoon | replacement (`beginSecondFactorReplacement`) |
| nieuwe persoon (AI-voorstel) | new_person suggestion |
| naamvariant | name_variant |
| gearchiveerd | archived |
| relatie | relation |
| map | folder |
| regel | rule |
| automatisering | automation |
| voorstellen (modus van een regel) | propose |
| terugdraaien | undo |
| taak | task |
| post | entry |
| op naam van | addressee |
| startset | preset |
| thuis | home |
| organisatie (heette zakelijk) | business |
| document | document |
| pagina | page |
| dagtekening | letter_date |
| afzender | sender |
| samenvatting | summary |
| zekerheid | confidence |
| bron (van een waarde) | quote |
| controleren | review |
| voorstel | proposal |
| label | label |
| geschiedenis | history (`DocumentEvent`) |
| Inbox (pagina: post die op jou wacht; route `inbox`; heette eerder "Te doen") | inbox |
| Archief (pagina: elke gecontroleerde brief en elk eigen document; route `archief`, `post` stuurt door) | archive (`listDocuments` `archived=true`) |
| Alle post (oude naam van Archief) | documents list |
| soort (brief of eigen document) | kind (`letter`, `document`) |
| eigen document | own document (`kind = document`) |
| titel | title |
| geldig tot | expires_on |
| herinner me … vooraf | remind_days |
| bewaren tot | retain_until |
| verloopt (taak bij geldig tot) | expiry (task type) |
| Controleren (wat een brief in de Inbox nodig heeft) | `inbox_state` `review` (status `needs_review` or `failed`) |
| Naam kiezen (wat een brief in de Inbox nodig heeft) | `inbox_state` `unassigned` |
| Bezig… (brief wordt nog gelezen, niets te doen) | `inbox_state` `new` (status `processing`) |
| naamherkenning | name matching |
| startset-regel | preset rule |
| handmatig (regel uitvoeren) | manual run |
| voorbeeld (regel om mee te beginnen) | rule template |
| betalen | pay |
| reageren | respond |
| bezwaar | object |
| aanvragen | apply |
| keuring | inspection |
| opzeggen | cancel |
| verlengen | renew |
| aangifte | file_tax |
| herstelblad | recovery sheet |
| back-up | backup |
| terugzetten, herstellen | restore |
| opruimen | sweep |
| hoofdsleutel | master key |
| back-updienst | keeper |
| bijwerken | update |
| versie | version |
| noodback-up | update fallback back-up (`update-backup` volume) |
| wijzigingslog | change log (`CHANGELOG.md`) |
| bestemming | destination |
| serverbeheerder | server admin (`User.is_server_admin`) |
| uitnodiging | invitation (`Invitation`) |
| herstellink | password reset link (`PasswordReset`) |
| sessie, "Waar je bent ingelogd" | session (`UserSession`) |
| logboek | audit log (`WorkspaceAuditEvent`, `ServerAuditEvent`) |
| melding (aan een account) | notice (`AccountNotice`) |
| intrekken (apparaat) | revoke |
| verlopen (koppeling, apparaat) | expired |
| werkruimte verlaten | leave |
| lid verwijderen | remove member |
| mijn post exporteren | member export (`MemberExport`) |
| koppellink | server link (`brievie://server#…`) |
| koppelbewijs | pairing proof |
| koppelcode | pairing code (`PairingCode`) |
| app-versie | app version |
| apparaat | device |
| uitgelogd, beëindigen (sessie) | end (a session) |
| Automatisch verwerken (de autopilot) | AI autopilot (`AISettings.auto_organise`, `auto_confirm`) |
| Automatisch door AI (kenmerk) | automatic (`automatic`, `confirmed_by_ai`, `created_by_ai`) |
| Zelf controleren | reopen (`reopenDocument`) |
| Iedereen ziet alle post | everyone sees all (`Workspace.everyone_sees_all`) |
| Afdelingen gebruiken (Thuis: groepen gebruiken) | departments enabled (`Workspace.departments_enabled`) |
| afdeling, groep | department (`Person.kind = department`) |
| leidinggevende (van een afdeling) | department lead (`DepartmentMember.is_lead`) |
| Beheerders lezen alle post | admins read all (`Workspace.admins_read_all`) |
| privé (brief) | restricted (`Document.visibility = restricted`) |
| lezer (van een privébrief) | reader (`DocumentReader`) |
| delen met | share (`DocumentShare`) |
| noodtoegang | emergency access (`Workspace.emergency_access`, `DocumentReader.reason = emergency`) |
| verdeelt post | sorter (`Membership.sorts_post`) |
| organisatie (soort werkruimte) | workspace kind `business` |
| alleen lezen (rol) | viewer |
| zoeken | search (`searchDocuments`) |
| fragment (stuk tekst bij een treffer) | snippet (`SnippetPartOut`) |
| Geen exacte treffer. Dit lijkt erop. | approximate match (`fuzzy`) |
| prullenbak | trash (`trashed_at`, `listTrash`) |
| verwijderen (naar de prullenbak) | trash (`trashDocument`) |
| terugzetten | restore (`restoreDocument`) |
| definitief verwijderen | purge (`purgeDocument`, `purge_started_at`) |
| prullenbak legen | empty trash (`emptyTrash`) |
| bewaartermijn | retention term (`retention.check_removal`) |
| dubbel, Dubbel?, mogelijk dubbel | duplicate (`DuplicateCandidate`, `listDuplicates`) |
| samenvoegen, Het is dezelfde brief | merge (`mergeDuplicate`) |
| Het zijn twee brieven | dismiss (`dismissDuplicate`) |
| Taak ook afronden | complete twin tasks (`complete_twin_tasks`, `task_twins`) |
| Mijn taken | my tasks (`listMyTasks`, `countMyTasks`, `part=mine`) |
| briefstatus | letter status (`letter_status`; never stored, derived from the review and the tasks) |
| Nieuw (status) | new (`letter_status=new`; not the per-user "ongelezen", which is `unread`) |
| Openstaand | open |
| Wacht op reactie | waiting (`Task.waiting_until`, shared) |
| Afgehandeld | handled |
| Te laat | overdue (marker `overdue`, not a status) |
| Uitgesteld | snoozed (`TaskSnooze`, personal) |
| Brief afhandelen | handle a letter (`handleDocument`) |
| Op te pakken | to pick up (`part=to_pick_up`) |
| Alle taken | all tasks (`part=all`) |
| Datum nodig, Datum invullen | needs a date (`needs_deadline`, `term_quote`), set a date (`setTaskDeadline`) |
| Afgerond, Afgevinkt door | done (`status=done`), completed by (`completed_by`) |
| Ik doe dit, Geef aan…, Niet meer aan mij | assign to self, hand over, release (`assignTask`) |
| Vrijgeven (beheerder, taak van een ander) | release (`assignTask`, `can_release`) |
| Mijn post | my post (`listDocuments?addressed_to_me=true`); the start page |
| Ook mijn afdeling / Ook mijn groep | include departments (`include_departments`) |
| Ongelezen (per lid, per brief) | unread (`DocumentReadMark`, `unread`); not "Nieuw", which is the letter's own "not yet checked" |
| Markeer als gelezen / ongelezen, Alles gelezen | mark read / unread (`markDocumentRead`, `markDocumentUnread`, `markDocumentsRead`) |
| Blijft liggen, In de Inbox te lang, Nog niet geopend | lingering (`listLingeringLetters`, `lingering_enabled`), too long in the Inbox, not opened (`addressee_opened_at`) |
| Werkruimte kiezen, Alle werkruimtes | workspace switcher (`/werkruimtes`) |
| Scanmap | scan folder (`ScanFolderSettings`, `apps.intake.scan_folder`; env `BRIEVIE_SCAN_DIR`; never "inbox", which is Te doen/Inbox) |
| map per persoon / afdeling | scan subfolder (`ScanFolder`) |
| mislukt (map) | `mislukt/`, the folder of refused files (`scan_rules.RESERVED`) |
| Wat moet je doen? (kaart) | action card (web `ActionCard`); the question people ask, SPEC 10 step 10 |
| Seintje (… dagen vooraf) | heads-up (`deadline_alert`, `User.alert_days`, `apps.tasks.alerts`); never "herinnering", which is a letter type and `remind_days` |
| Binnenkort (groep in Mijn taken) | coming up: the open tasks of part `mine` whose `alert_due` is true |
| Agendalink | calendar link (`CalendarFeed`) |
| Betaalgegevens | payment details (`payee_name`, `iban`, `payment_reference`) |
| Betalingskenmerk | payment reference (`payment_reference`) |
| Bezwaar maken kan tot | objection possible until (`object` task, `deadline_rule`) |
| Bewaartermijn (standaard) | retention period, default (`Workspace.retention_years`, `Label.retention_years`); "Bewaren tot" stays the date |
| Notitie | note (`DocumentNote`) |
| Opslagcontrole | storage check (`apps.documents.integrity`, `IntegrityRound`) |
| Als je niets doet | if you do nothing (`consequence`, an extraction field) |
| koppeling | integration (`Integration`, `apps.integrations`) |
| levering (wat naar een koppeling gaat) | delivery (`OutboundDelivery`, job `deliver`) |
| toestemming voor een adres | outbound consent (`OutboundConsentEvent`, `Integration.consented_address`) |
| courier (het proces dat naar buiten belt) | `courier` (s6 service, uid 10008, queues `outbound` and `mail`) |
| Koppelingen (pagina) | integrations page (`/w/<id>/instellingen/koppelingen`, `listIntegrations`) |
| Versturen naar (regelactie) | rule action `send_to` (`integration_id`); history `sent_to` |
| geheim (van een webhook) | webhook secret (`webhook_secret`, shown once; header `Brievie-Signature`) |
| Naar Paperless (op de briefpagina) | `sendDocument` (origin `member`, `private_confirmed`); list `listDocumentDeliveries` |
| API-sleutel (van Paperless) | Paperless token (`IntegrationIn.token`, write-only, sealed; never answered) |
| Wordt verwerkt in Paperless | a `sent` Paperless delivery whose task is not done (`remote_id` `task:<id>`; done: `doc:<n>`) |

## English in the interface

The web interface and the server's messages speak Dutch (the source) and English. The
table above names the code; this one fixes the English **words the user reads**, the
same in the web, the server's messages and the iPhone app (`Brievie_ios`
`docs/GLOSSARY-en.md`; copy changes both ways). Plain and friendly, sentence case,
American spelling ("organize", "color"), readable for British readers too. Not
translated: the content of letters, names of persons and labels a user made, the
AI's summaries and tasks (their language is the workspace setting "Samenvattingen",
`summary_language`). Start-set labels and their rules are created in the language of
the request that creates the workspace and keep that name.

| Dutch | English | Note |
|---|---|---|
| post (alle brieven samen) | mail | "All mail", "Search your mail". Never "post", except the name "Mijn post": "My post" (decision B1, 21-11-2026; it pairs with "My tasks"). |
| brief | letter | One item. "Letter date" for dagtekening. |
| Archief | Archive | Menu, page. Replaces "Alle post" / "All mail" as the list of everything reviewed. |
| Alle post (oude naam van Archief) | All mail (old name of Archive) | Removed one release after the archive ships. |
| Eigen document / document (soort) | Own document / document (kind) | A letter stays "brief" / "letter". Never "stuk". |
| Soort (brief of document) | Kind (letter or document) | The filter name "Soort"; not "Type". |
| Type: Identiteitsbewijs, Diploma, Garantiebewijs, Belastingaangifte, Medisch | ID document, Diploma, Warranty, Tax return, Medical | The five types of own documents. |
| Document toevoegen | Add a document | |
| Dit document bewaren / Bewaren | Keep this document / Keep | |
| Titel | Title | |
| Datum / Datum brief | Date / Letter date | `letter_date`: "Datum" for a document. |
| Van wie | Belongs to | The person or department of an own document. |
| Geldig tot | Valid until | `expires_on`. |
| Herinner me … vooraf | Remind me … ahead | 7, 30, 60 or 90 days. |
| Bewaren tot | Keep until | `retain_until`. "Bewaren tot 1 jan 2031. Weet je het zeker?": "Keep until Jan 1, 2031. Are you sure?" |
| Alleen voor deze persoon | Only for this person | |
| Niet naar AI (brief) | Not sent to AI | `Document.never_to_ai`: no AI service reads the letter, also not a local one. Only for a letter; a label's is "Nooit naar AI". Written with capitals, also in running text. |
| Nooit naar AI (label) | Never sent to AI | `Label.never_to_ai`: a letter with the label is not sent to an AI service, once the label is on it (or a rule would give it before reading). |
| Nooit naar AI (uitzondering) | Never sent to AI | `AIExclusion`: a person, sender, subject or the scan folder whose letters no AI service reads, also not a local one. A row is "Nooit", no row is "Naar AI". |
| Uitzondering | Exception | One choice "Nooit naar AI" of the workspace (`listAiExclusions`, `setAiExclusion`; `exclusion` in code). A member reads only "Er zijn uitzonderingen" (There are exceptions; `exceptions` of `getAiChoices`). |
| Onderwerp (uitzondering) | Subject | What a letter is about, by its words: gezondheid (`health`), schulden (`debt`), politie of justitie (`justice`) in `apps.pipeline.subjects`. Not the line "Betreft" and not a label. |
| Scanmap (uitzondering) | Scan folder | The exception for every letter from the scan folder: kind `source`, code `watch_folder`. |
| Keuze van de werkruimte (verzendlogboek) | Choice of the workspace | Outcome `excluded_choice`: an exception kept the letter home. The log never says which one; the letter says the kind (`Document.ai_kept_reason`). |
| Adres niet op je eigen netwerk (verzendlogboek) | Address not on your own network | Outcome `address_refused`: the address of the local AI leads off the own network, so nothing was sent. The letter failed with `ai_address_refused`. |
| AI en privacy | AI and privacy | The page (it was called "AI"). Its blocks: "Waar" (Where), "1. Wat doet de AI?" (What does the AI do?), "2. Wat gaat mee?" (What goes along?), "3. Welke brieven niet?" (Which letters do not go?), "4. Wat is er verstuurd?" (What was sent?), "Dit staat altijd aan" (This is always on). |
| Stand | State | Uit, Streng, Gemaskeerd or Volledig: the top of the page. Off is `mode` `off`, the others are `privacy_preset`. |
| Aangepast | Customized | "Gemaskeerd, aangepast": something differs from the standard of the stand (`differs` of `getAiChoices`). Derived, never stored. |
| Pauze / Hervatten | Pause / Resume | `AISettings.paused`, `pauseAi`: nothing goes to the AI, every choice stays. A letter read then says "Gelezen zonder AI: de AI stond op pauze." (`Document.ai_kept_reason` `paused`). Not "uitzetten". |
| Samenvatting | Summary | Task `summary`. |
| Taken en termijnen | Tasks and deadlines | Task `actions`. |
| Betaalgegevens | Payment details | Task `payment`. |
| Personen herkennen | Recognize persons | Task `persons`: whether the list of persons goes along and the AI chooses who the letter is for. |
| Labels voorstellen | Suggest labels | `AISettings.privacy_label_names` (`labels` in `updateAiChoices`): whether the label names go along, also on the own network. The log calls it "Namen van labels meesturen" (Send the names of labels). |
| Verzendlogboek AI | AI send log | `AIRequestLog`: what went to the AI service, or was kept from it. Counts and codes only. The block "4. Wat is er verstuurd?" for an administrator. |
| Wat is er van deze brief naar de AI gestuurd? | What of this letter was sent to the AI? | `listDocumentAiRequests`, on the letter's page, for everyone who may read the letter. |
| Leesbaar mee kon gaan | Could go along readable | `shared` of a row: the kinds of data that were no code. "Kon": the letter need not hold them. |
| Privacy-instelling (AI) | Privacy setting (AI) | `AISettings.privacy_preset`: how much of a letter goes to an external AI service. |
| Gemaskeerd | Masked | Preset `masked` (default): the names of the workspace's persons, addresses, contact details and numbers that Brievie recognizes become codes; other names stay. Never "anoniem"/"anonymous". |
| Streng | Strict | Preset `strict`: as Masked, also a name after a title or salutation, a known sender (`[AFZENDER]`), roles (`[ONTVANGER]`); the label names are off by default (then no label suggestions). |
| Volledig | Full | Preset `full`: only a BSN that Brievie recognizes is masked, and the persons it recognizes in the letter go by name; needs its own agreement. |
| Code (in de tekst) | Code | A tag such as `[PERSOON_1]` that stands for what was masked. |
| AI-dienst op internet | AI service on the internet | `mode` `external`. On screens never "externe AI(-dienst)"; the counterpart is "AI op je eigen netwerk" (`local`). |
| Wat ziet de AI? | What does the AI see? | `previewAiRequest` / `previewAiPrivacySample`: the exact request, computed now, never stored. |
| Laatste controle | Last check | The guard (`guard_scan`): finds it still something, nothing is sent (`blocked_by_guard`). |
| Koppeling / Koppelingen | Connection / Connections | Settings page and audit log. "Webhook" stays "webhook". |
| Versturen naar | Send to | The rule action; history "Rule X sent this letter to Tickets". |
| Geheim (webhook) | Secret | "You see this secret only once." |
| Naar Paperless / Opnieuw sturen | To Paperless / Send again | Letter page. "Paperless" and "Paperless-ngx" stay as they are. |
| API-sleutel van Paperless | Paperless API key | Koppelingen. |
| Loopt af / Verlopen | Expiring / Expired | |
| Verloopt (taak) | Expires | The task an end date becomes. |
| Alles exporteren / Mijn archief exporteren | Export everything / Export my archive | Admin / member. |
| De tekst is niet gelezen | The text could not be read | |
| Inbox | Inbox | The list of letters that wait for you; it was called "Te doen" / "To do" before. |
| Controleren / Te controleren | Check / To check | "Check it yourself" for Zelf controleren. |
| Naam kiezen | Choose a name | |
| Bezig… | Processing… | |
| termijn, uiterlijk | deadline | Never "term" or "due date"; "Deadline {date}" on a task. Vervaldatum (invoice field) is "Due date". |
| taak | task | |
| Scanmap | Scan folder | The folder on the NAS where a scanner drops letters. |
| Niet meer lezen | Stop reading | A person's or department's folder; nothing on the NAS changes. |
| werkruimte | workspace | |
| Thuis / Organisatie | Home / Organisation | The kind of a workspace (`home`, `business`); "Zakelijk" is no longer shown. |
| lid | member | |
| Alleen lezen (rol; heette meekijker) | Read only | The role `viewer`; its badge says "Read only" (R29). |
| Toegang tot je post | Access to your mail | A person gives a member sight of the post on their name (`PostGrant`). |
| Meekijken (niveau) | View | Level `see`: read only. Not the old name of the role Alleen lezen. |
| Helpen (niveau) | Help | Level `handle`. |
| Hulp | Helper | A member who sees only what was given (`is_helper`). |
| Vervanger | Substitute | The `handle` preset with an end date. |
| namens | for | "Anne namens Mama": "Anne for Mama". |
| beheerder | admin | serverbeheerder: server admin. |
| koppelen / ontkoppelen | pair / unpair | koppelcode: pairing code; koppelgegevens: pairing details; "App koppelen" page: Devices. |
| apparaat | device | |
| afdeling | department | |
| groep (Thuis) | group | What an Organisatie calls "afdeling" (R51). |
| Verdeelt post | Sorts post | The flag of a member who gets the post nobody else reads. |
| post zonder naam | unnamed post | |
| Iedereen ziet alle post / Eigen post | Everyone sees all post / Own post | The two positions of "Wie ziet wat". |
| Wie ziet wat; Wie kan mijn post zien?; Wie kan deze brief zien? | Who sees what; Who can see my post?; Who can see this letter? | |
| Soort gebruik | Kind of use | Thuis or Organisatie on "Wie ziet wat"; a starting point, not a mode. |
| Zo is Brievie nu ingesteld | This is how Brievie is set up now | The page after installation (`/w/<id>/ingesteld`). |
| Toewijzen | Assign | What a letter without a name waits for while departments are on; "Naam kiezen" without them. |
| Voor mij; Zonder naam | For me; Unnamed | The chips of the Inbox. |
| Privé maken; Delen met; Niet meer privé | Make private; Share with; No longer private | On a letter. |
| Noodtoegang | Emergency access | |
| Zorg-post is privé | Care post is private | The label Zorg is "Healthcare" in English. |
| Leidinggevende | Lead | Of a department. |
| persoon | person | One person; "Persons" where the old list is meant. |
| Mensen | People | The section with everybody who can get mail, each with an account state. |
| niet actief / uitgenodigd / actief / uitgeschakeld | not active / invited / active / switched off | The account state of a person. |
| nooit ingelogd; laatst ingelogd | never signed in; last signed in | "Last in the app" for the newest use of a paired device. |
| Uitnodigen; Opnieuw uitnodigen | Invite; Invite again | |
| Opnieuw versturen; Intrekken | Send again; Withdraw | Of a pending invitation. |
| Uitschakelen | Switch off | An account; the person and their mail stay. |
| Nieuwe persoon | New person | In the addressee picker, and the AI's proposal of a name nobody has. |
| Beheerd door | Managed by | A member who reads the mail of a person without an active account. |
| op naam van, geadresseerde | addressed to, addressee | "Address to" for the rule action. |
| afzender | sender | |
| samenvatting | summary | |
| voorstel | suggestion | negeren: dismiss. |
| regel | rule | Automatisering: Automation. |
| Toepassen op N gekozen brieven | Apply to N chosen letters | The ticks on a rule's test result. |
| startset | starter set | |
| Automatisch toepassen | Apply automatically | |
| Automatisch verwerken (autopilot) | Autopilot | "Confirm letters automatically", "File letters under persons and labels automatically". |
| Automatisch door AI / door regel | Automatically by AI / by rule | |
| bevestigen | confirm | |
| terugdraaien | undo | |
| herstelblad | recovery sheet | |
| tweestapsverificatie | two-step verification | Never "2FA" or "MFA" in the interface. Aanzetten / Uitzetten: switch on / switch off; wissen (by an admin): clear. |
| herstelcode | recovery code | |
| authenticator-app | authenticator app | |
| Beveiliging | Security | The page of your own two-step verification. |
| Nieuwe telefoon | New phone | Moving two-step verification to another phone. |
| prullenbak | Trash | verwijderen: delete (to the trash); definitief verwijderen: delete permanently; terugzetten: restore; prullenbak legen: empty trash. |
| dubbele brief | duplicate letter | Never "double" or "copy". Dubbel?: "Duplicate?"; Mogelijk dubbel: "Possible duplicate". |
| samenvoegen, Het is dezelfde brief / Het zijn twee brieven | merge, "It is the same letter" / "They are two letters" | |
| Taak ook afronden | Also complete the task | The checkbox when a merge would leave a twin task open. |
| Mijn taken | My tasks | The page and the first navigation entry. |
| Op te pakken | To pick up | Department and unnamed post in an organisation; "Ik doe dit": "I'll do it". |
| Alle taken | All tasks | |
| Datum nodig / Datum invullen | Needs a date / Set a date | |
| Afgerond / Afgevinkt door Anne | Done / Ticked off by Anne | "Toch niet klaar": "Not done after all". |
| Geef aan… / Niet meer aan mij | Hand over… / Not mine any more | Vrijgeven (an admin, on someone else's task): "Release". |
| Mijn post | My post | The start page; "Ook mijn afdeling": "Include my department" (home: "Ook mijn groep", "Include my group"). |
| Ongelezen | Unread | Per member. Markeer als gelezen / ongelezen: "Mark as read" / "Mark as unread"; Alles gelezen: "Mark all read"; Alleen ongelezen: "Unread only". |
| Blijft liggen | Lying too long | "ligt er 4 dagen": "waiting 4 days"; In de Inbox te lang: "Too long in the Inbox"; Nog niet geopend: "Not opened yet". |
| Werkruimte kiezen / Alle werkruimtes | Choose workspace / All workspaces | The switcher's button: "Workspace: Bedrijf. Choose another workspace". |
| Instellingen | Settings | At the bottom of the menu, for everyone: Jouw account (Your account), Apparaten (Devices), Wie kan mijn post zien? (Who can see my post?), AI en privacy (AI and privacy); an admin also gets "Werkruimte Bedrijf" (Workspace Bedrijf) and Logboek (Log). |
| Doet: Anne | Doing it: Anne | Someone else's task, shown without buttons to a member. |
| Ik doe dit / Vrijgeven | I'll do it / Release | "Ik doe dit" only on a task nobody has; "Vrijgeven" is an admin's on someone else's task. |
| herstellink | reset link | |
| back-up | backup | |
| logboek | log | Serverlogboek: Server log. |
| inloggen / uitloggen | sign in / sign out | |
| installatiecode | setup code | |
| noodtoegang | emergency access | |
| privé | private | |
| export, exporteren | export | |
| BSN | BSN | Explained where it matters ("citizen service number"). |
| Belastingdienst, KVK, WOZ, APK, DUO | (unchanged) | Dutch names of Dutch things. |
| Taak: betalen, reageren, bezwaar maken, aanvragen, keuring, opzeggen, verlengen, aangifte | Pay, Respond, File an objection, Apply, Inspection, Cancel contract, Renew, File a return | "Object" and "Cancel" alone read as a noun and a button. |
| Soort: factuur, aanslag, beschikking, rekening, herinnering, aanmaning, polis, jaaropgave, loonstrook, bonnetje | Invoice, Tax assessment, Decision, Bill, Reminder, Payment demand, Policy, Annual statement, Payslip, Receipt | |
| Nieuw / Openstaand / Wacht op reactie / Afgehandeld / Te laat | New / Open / Waiting for a reply / Handled / Overdue | Letter status. "Nieuw" is a status of the letter (not yet checked), unlike "ongelezen" (Unread), which is per person. |
| Uitgesteld tot 1 dec | Snoozed until 1 Dec | Personal; only you see it. |
| Brief afhandelen | Mark letter as handled | Button; the dialog lists the tasks it ticks off. |
| Wachten voorbij sinds 3 dec | Waiting ended on 3 Dec | Marker on a task whose waiting date arrived. |
| Van buiten bereikbaar | External access | The settings page and the docs section; "away from home" in running text. |
| publiek adres | public address | The tunnel's or own proxy's name (`BRIEVIE_PUBLIC_HOSTNAME`). |
| eigen reverse proxy | own reverse proxy | |
| tunnel (Cloudflare Tunnel) | tunnel (Cloudflare Tunnel) | Your own, outside Brievie. |
| Thuisnetwerk | Home network | |
| Brief toevoegen | Add letter | The web's upload of PDFs and photos (intake). |
| Document toevoegen | Add document | An own document by upload, with its archive fields. |
| Origineel (downloaden) | Original (download original) | The file as it was uploaded, kept next to the pages. |
| Scanmap | Scan folder | Phase 2 of the intake; `scan` in code (not "inbox"). |
| Wat moet je doen? | What do you need to do? | The card on a confirmed letter. |
| Uitleg door AI | Explained by AI | Label on the card's explanation when an AI wrote it (AI Act art. 50). |
| Staat in de brief | Stated in the letter | Where a task's date comes from. |
| Waar staat dit? | Where does it say this? | Button that shows the letter's own words. |
| Zelf ingevuld | Filled in by hand | A date or term a person typed; "Datum zelf ingevuld" in My tasks. |
| Seintje, … dagen vooraf | Heads-up, … days ahead | One setting per person (Settings, Your account); nothing is sent, the list shows it. Not "reminder" (a letter type). |
| Binnenkort | Coming up | Group at the top of My tasks. |
| Agendalink | Calendar link | Not "iCal" or "feed". |
| Betaalgegevens | Payment details | |
| Betalingskenmerk | Payment reference | |
| Bezwaar maken kan tot | Objection possible until | |
| Bewaartermijn (standaard) | Retention period (default) | "Bewaren tot" stays "Keep until". |
| Notitie | Note | Shared with everyone who sees the letter. |
| Opslagcontrole | Storage check | Not "integrity". |
| Als je niets doet | If you do nothing | Shown only when the letter says so. |
