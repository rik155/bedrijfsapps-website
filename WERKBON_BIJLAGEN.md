# Bestanden bij werkbonnen

Open op kantoor een opgeslagen werkbon. Bij **Bijlagen van kantoor** staat **Bestand toevoegen**. Meerdere bestanden kunnen tegelijk worden geselecteerd. Medewerkers zien in dezelfde werkbon de bestandsnaam en **Openen**. PDF en ondersteunde afbeeldingen openen in de browser; andere bestandstypen worden gedownload om met een geschikte app te openen.

Maximaal 15 MB per bestand en 20 bestanden per werkbon. Uploaden en verwijderen zijn kantooracties. De bestaande toegangsregeling wordt hergebruikt. Een ondertekende bon behoudt zijn bijlagen en is niet meer aanpasbaar. Verplaatsen van een bon naar de prullenbak blokkeert ook de bestandslinks; herstellen maakt ze weer beschikbaar.

## VPS-update

Gebruik `python3 deploy_werkbon_bijlagen.py --release VOLLEDIGE_COMMIT_SHA`. Het script haalt uitsluitend de nieuwe bijlagenmodule, JavaScript en tests op. De huidige werkbonnenmodule en template worden vanuit de draaiende container gekopieerd. Alleen een import en scriptverwijzing worden toegevoegd; actuele toegang, terugknoppen, bonnen en opslag blijven daarmee behouden.

Voor de update draaien negen functionele tests met een tijdelijke database in de bestaande containeromgeving. Bij een afwijkende versie stopt de update. Daarna worden de bijlagenbestanden en koppelingen bijgewerkt en wordt alleen `bedrijfsapps-website` herstart. Na de herstart wordt gecontroleerd of het scherm en script bereikbaar zijn. Een mislukking herstelt de oorspronkelijke bestanden. Back-ups staan onder `~/janbos-backups/werkbon-bijlagen-*`. De broncheckout onder `~/bedrijfsapps-website` wordt ook bijgewerkt wanneer de werkbonnenmodule daar aanwezig is; de installer meldt het wanneer die checkout niet beschikbaar is.

## Ontwikkelcontrole

`python -m pytest -q tests`

`node --check werkbonnen/static/attachments.js`
