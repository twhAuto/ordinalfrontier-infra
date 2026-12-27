#!/usr/bin/env python3
"""List what a plan report would change in production; exit 3 when that is anything."""
import json
from pathlib import Path
import sys


def tasks(report):
    return [task['task'] for task in report['tasks'] if task['changed']]


def monitoring(report):
    changes = [f'{action} {name}' for name, action in report['changes'].items()]
    return changes + ([] if report['kibana'] == 'unchanged' else ['Kibana setup: ' + report['kibana']])


# Each operation writes its own kind of report. A report without its key is an error, not "none".
CHANGES = {
    'host': tasks,
    'vm': lambda report: [' and '.join(change['actions']) + ' ' + change['address'] for change in report['changes']],
    'k3s': tasks,
    'cli': lambda report: report['repairs'],
    'observability': monitoring,
}


def main():
    if len(sys.argv) != 3 or sys.argv[1] not in CHANGES:
        print(f'Usage: {sys.argv[0]} {"|".join(CHANGES)} REPORT', file=sys.stderr)
        return 2
    report = json.loads(Path(sys.argv[2]).read_text())
    if report['action'] != 'plan':
        raise ValueError('Expected the report of a plan')
    changes = CHANGES[sys.argv[1]](report)
    print('Planned changes:' + ('' if changes else ' none'))
    for change in changes:
        print('  ' + change)
    return 3 if changes else 0


if __name__ == '__main__':
    sys.exit(main())
