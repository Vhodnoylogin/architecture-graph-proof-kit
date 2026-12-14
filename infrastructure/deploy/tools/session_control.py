"""Recognize standalone stop requests and format bounded session recovery information."""
import json
import re
import unicodedata


_STOP = re.compile(
    r'(?:пожалуйста[ ,]+)?(?:'
    r'(?:сохрани(?:те)?(?: (?:всю |мою |нашу |текущую |сделанную |проделанную )?работу)?|сохранись)'
    r'[ ,]+(?:и |затем )?(?:остановись|остановитесь|останови работу|завершись|заверши работу)'
    r'|(?:остановись|остановитесь)[ ,]+(?:и )?сохрани(?:сь| работу))'
    r'|(?:please[ ,]+)?save (?:the |our |my )?(?:current )?work and stop')


def stop_requested(prompt):
    """Quotes, examples, negations, and mentions of a command in longer prose are not commands."""
    if not isinstance(prompt, str) or len(prompt) > 300:
        return False
    clean = ' '.join(unicodedata.normalize('NFKC', prompt).strip().casefold().split()).rstrip('.! ')
    return bool(_STOP.fullmatch(clean))


def is_resume_prompt(prompt):
    if not isinstance(prompt, str):
        return False
    clean = ' '.join(prompt.strip().casefold().split()).strip('.! ')
    return clean in {'продолжай', 'продолжай работу', 'возобнови работу', 'продолжить работу',
                     'пожалуйста, продолжай', 'пожалуйста, продолжай работу',
                     'resume', 'resume work', 'continue working'}


def message(event, text):
    return {'systemMessage': text, 'hookSpecificOutput': {'hookEventName': event, 'additionalContext': text}}


def stop_context(report):
    details = json.dumps(report, ensure_ascii=False, sort_keys=True)
    retry = (' Retry the checkpoint with AGPK ["session-save-stop"] if the workspace is available.'
             if report.get('snapshot') in {'incomplete', 'route-unavailable'} else '')
    return f'Owner requested a stop. Report this checkpoint and end the turn. {details}{retry}'


def context(report):
    """Surface only startup conditions that call for recovery or resuming."""
    notes = []
    for role, record in report['repositories'].items():
        if record['status'] == 'unavailable':
            notes.append(role + ' unavailable: ' + record['reason'])
    if report['phase'] == 'paused':
        notes.append('This chat was paused by its owner. The owner can resume this chat with '
                     '«Продолжай работу» or "Resume work".')
    if notes:
        notes.append('Inspect the workspace and any saved checkpoint with AGPK ["session-status"].')
    return ' '.join(notes)
