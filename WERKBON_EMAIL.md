# Werkbonnen automatisch e-mailen

Na **Ondertekenen en afronden** wordt de ondertekende werkbon als PDF naar het e-mailadres van de klant en in BCC naar kantoor gestuurd. Het standaardkantooradres is **info@janbosschilderwerken.nl**. Foto’s vóór/na en de klantondertekening staan in de PDF. Losse geüploade documenten blijven via de werkbon beschikbaar; ze worden niet met de e-mail meegestuurd.

Bij de werkbon staat de verzendstatus. Verzonden betekent dat Brevo de verzending met een bericht-ID heeft bevestigd; het is geen bevestiging van ontvangst in de inbox. Bij een duidelijke afwijzing kan kantoor opnieuw proberen. Een onzekere uitkomst na bijvoorbeeld een timeout wordt niet automatisch herhaald om dubbele mail te beperken; kantoor moet eerst controleren of de mail is aangekomen. Alleen bij een expliciete tijdelijke limiet van de maildienst wordt automatisch opnieuw geprobeerd, maximaal vijf pogingen.

De ondertekende werkbon en de wachtrij worden in dezelfde SQLite-transactie vastgelegd. De wachtrij blijft na herstart behouden. Een achtergrondtaak verwerkt nieuwe berichten zonder dat een browser open hoeft te blijven. Bestaande, al ondertekende bonnen worden bij installatie niet in bulk verzonden. Kantoor kan zo’n bon expliciet e-mailen. Nieuwe bonnen worden bij ondertekenen vanzelf toegevoegd. Opnieuw klikken op een al bevestigde verzending verstuurt niet opnieuw. Een verwijderde bon wordt niet uit de wachtrij verzonden.

## Instellingen en uitrol

De VPS-installer gebruikt de bestaande Brevo-instellingen van de kantoorapp, de bekende project-.env of de Regielijst/Glaszetter-container. Als er geen volledige configuratie is, vraagt hij op de VPS om de bestaande API-sleutel (verborgen invoer) en een in Brevo geverifieerd afzenderadres. De geheime sleutel hoort niet in chat of Git. De privéconfiguratie staat met rechten 600 in `.mail-config.json` binnen de bestaande werkbonnenopslag. `WERKBON_BREVO_API_KEY`, `WERKBON_MAIL_FROM_EMAIL`, `WERKBON_MAIL_FROM_NAME` en `WERKBON_MAIL_OFFICE` kunnen deze werkboninstellingen expliciet overschrijven.

Gebruik `python3 deploy_werkbon_mail.py --release VOLLEDIGE_COMMIT_SHA` op de VPS. De huidige module wordt behouden; de installer voegt alleen de mailmodule, JavaScript en twee koppelingen toe. Vijftien mailtests draaien vooraf met een tijdelijke database en een nagebootste maildienst; er worden daarbij geen echte klantmails verzonden. De bestaande broncheckout wordt ook bijgewerkt wanneer de module daar aanwezig is. Bij fouten na de herstart worden oorspronkelijke codebestanden hersteld. De mailwachtrij, snapshots en configuratie blijven op het blijvende volume bewaard.

Controleer bij de eerste echte afgeronde werkbon zowel de verzendstatus als de ontvangst bij klant en kantoor. Een echte aflevering wordt niet door de test-maildienst gevalideerd.
