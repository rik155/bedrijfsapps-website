# Werkbonnen versturen via de App-mailbox

Afzender: **App@janbosschilderwerken.nl**. De klant krijgt de ondertekende werkbon als PDF en kantoor krijgt een kopie op **info@janbosschilderwerken.nl**. De bestaande wachtrij, PDF met foto’s en handtekening en verzendstatus blijven behouden.

De installer probeert de bekende mailhost `mail.janbosschilderwerken.nl` op poort 587 met STARTTLS en daarna 465 met SSL/TLS. Dit is een kandidaat op basis van de bekende inkomende mailhost; pas een geslaagde SMTP-/TLS-controle bevestigt dat de host voor uitgaande mail bruikbaar is. Er wordt niet teruggevallen op een onbeveiligde verbinding. Certificaten en servernaam worden gecontroleerd. De servernaam kan bij de installatie worden aangepast.

Na de verbindingstest wordt om de gebruikersnaam (standaard App@janbosschilderwerken.nl) en het mailbox- of appwachtwoord gevraagd. Wachtwoordinvoer is verborgen. Vervolgens worden aanmelding en het afzenderadres gecontroleerd, zonder een bericht te versturen. De configuratie wordt pas na de functionele tests opgeslagen in `.smtp-config.json`, met rechten 600 in de bestaande werkbonnenopslag. De oude Brevo-configuratie blijft bestaan maar wordt bij deze SMTP-configuratie niet gebruikt. Bij mislukte uitrol wordt de vorige SMTP-configuratie hersteld.

Elke ontvanger krijgt een afzonderlijke SMTP-envelope. Na acceptatie wordt die ontvanger direct vastgelegd. Als alleen de klant of alleen kantoor is geaccepteerd, wordt dat als gedeeltelijke verzending getoond; bij een volgende poging worden alleen nog niet bevestigde ontvangers benaderd. Een verbinding die tijdens het versturen wegvalt krijgt de status onzeker en wordt niet automatisch opnieuw geprobeerd. Een SMTP-acceptatie is geen bevestiging van aflevering in de inbox.

Gebruik de VPS-installer `python3 deploy_werkbon_smtp.py --release VOLLEDIGE_COMMIT_SHA`. Daarna kan kantoor bij de eerder mislukte werkbon **Opnieuw proberen** kiezen. Controleer de ontvangst bij klant en kantoor. De automatische tests gebruiken nagebootste SMTP-servers; de echte server en mailbox worden pas op de VPS gecontroleerd.
