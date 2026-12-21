"""Authenticated SMTP submission over verified TLS."""
from email.message import EmailMessage
from email.policy import SMTP as SMTP_POLICY
from email.utils import formataddr, formatdate
import smtplib
import ssl


def connect(config, timeout=45):
    context = ssl.create_default_context()
    client = None
    try:
        if config['smtp_security'] == 'ssl':
            client = smtplib.SMTP_SSL(config['smtp_host'], int(config['smtp_port']),
                                      context=context, timeout=timeout)
            client.ehlo()
        elif config['smtp_security'] == 'starttls':
            client = smtplib.SMTP(config['smtp_host'], int(config['smtp_port']), timeout=timeout)
            client.ehlo()
            if not client.has_extn('starttls'):
                raise smtplib.SMTPNotSupportedError('De mailserver biedt geen STARTTLS aan.')
            client.starttls(context=context)
            client.ehlo()
        else:
            raise ValueError('Gebruik SSL/TLS of STARTTLS.')
        return client
    except BaseException:
        if client:
            client.close()
        raise


def close(client):
    if client:
        try:
            client.quit()
        except (OSError, smtplib.SMTPException):
            pass
        finally:
            client.close()


def send(config, body, document, delivered, on_accepted):
    """Report each accepted recipient before attempting the next one."""
    targets = []
    for item in body['to'] + body.get('bcc', []):
        if item['email'].casefold() not in {address.casefold() for address in targets}:
            targets.append(item['email'])
    accepted = {address.casefold() for address in delivered}
    message = EmailMessage(policy=SMTP_POLICY)
    message['From'] = formataddr((config['sender_name'], config['sender_email']))
    message['To'] = ', '.join(item['email'] for item in body['to'])
    message['Reply-To'] = body['replyTo']['email']
    message['Subject'] = body['subject']
    message['Date'] = formatdate(usegmt=True)
    message_id = '<' + body['headers']['IdempotencyKey'] + '@' + config['sender_email'].rsplit('@', 1)[1] + '>'
    message['Message-ID'] = message_id
    message.set_content(body['textContent'])
    message.add_attachment(document, maintype='application', subtype='pdf',
                           filename=body['attachment'][0]['name'])
    client = None
    phase = 'connecting'
    errors = []

    def result(state, error='', temporary=False):
        if accepted and state == 'failed':
            state = 'partial'
        return dict(state=state, error=error, temporary=temporary,
                    message_id=message_id if state == 'sent' else '')

    try:
        pending = [address for address in targets if address.casefold() not in accepted]
        if not pending:
            return result('sent')
        client = connect(config)
        phase = 'authentication'
        client.login(config['smtp_username'], config['smtp_password'])
        for address in pending:
            phase = 'sending'
            try:
                refused = client.send_message(message, from_addr=config['sender_email'], to_addrs=[address])
                if refused:
                    codes = [int(value[0]) for value in refused.values()]
                    errors.append(any(400 <= code < 500 for code in codes))
                    continue
            except smtplib.SMTPRecipientsRefused as error:
                codes = [int(value[0]) for value in error.recipients.values()]
                errors.append(any(400 <= code < 500 for code in codes))
                continue
            except smtplib.SMTPDataError as error:
                errors.append(400 <= error.smtp_code < 500)
                continue
            phase = 'recording'
            on_accepted(address)
            accepted.add(address.casefold())
            phase = 'ready'
        if all(address.casefold() in accepted for address in targets):
            return result('sent')
        return result('failed', 'De mailserver heeft een of meer ontvangers geweigerd.',
                      temporary=bool(errors) and all(errors))
    except smtplib.SMTPAuthenticationError:
        return result('failed', 'De mailserver weigert de gebruikersnaam of het (app)wachtwoord.')
    except smtplib.SMTPSenderRefused:
        return result('failed', 'De mailserver staat dit afzenderadres niet toe.')
    except ssl.SSLCertVerificationError:
        return result('failed', 'Het certificaat van de mailserver is ongeldig voor deze servernaam.')
    except smtplib.SMTPNotSupportedError:
        return result('failed', 'De mailserver ondersteunt de vereiste beveiligde aanmelding niet.')
    except smtplib.SMTPResponseException as error:
        return result('failed', 'De mailserver weigert de verbinding (SMTP ' + str(error.smtp_code) + ').',
                      temporary=400 <= error.smtp_code < 500)
    except (OSError, smtplib.SMTPException):
        if phase in ('sending', 'recording'):
            return result('unknown', 'De verbinding is tijdens verzending onderbroken. Controleer eerst of de mail is aangekomen.')
        return result('failed', 'Er is geen verbinding met de uitgaande mailserver. Probeer het later opnieuw.',
                      temporary=True)
    except Exception:
        if phase in ('sending', 'recording'):
            return result('unknown', 'De verzendbevestiging kon niet worden vastgelegd. Controleer eerst of de mail is aangekomen.')
        return result('failed', 'De e-mail kon niet voor SMTP worden voorbereid.')
    finally:
        close(client)
