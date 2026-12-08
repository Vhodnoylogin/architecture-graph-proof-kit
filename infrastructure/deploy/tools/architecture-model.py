#!/usr/bin/env python3
"""Inspect a product architecture and verify its composed Lean judgments."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

import dependency_graph as graph
import product_architecture as architecture


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('check', 'trace', 'verify'):
        command = commands.add_parser(name)
        command.add_argument('model', type=Path)
        if name == 'trace':
            command.add_argument('node')
        if name == 'verify':
            command.add_argument('proofs', type=Path)
            command.add_argument('--lean-binding', type=Path, required=True)
            command.add_argument('--project-id')
            command.add_argument('--historical', action='store_true',
                                 help='replay the original version 1 rules for an archived receipt')
    args = parser.parse_args(argv)
    try:
        model = graph.parse(args.model.read_bytes())
        if args.command == 'check':
            result = {'status': 'structure-valid', 'topology': architecture.validate(model),
                      'coverage': architecture.coverage(model)}
        elif args.command == 'trace':
            result = architecture.trace(model, args.node)
        else:
            result = architecture.verify(model, graph.parse(args.proofs.read_bytes()),
                                         graph.parse(args.lean_binding.read_bytes()), project_id=args.project_id,
                                         historical=args.historical)
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        print(json.dumps({'status': 'blocked', 'reason': str(error)}, ensure_ascii=True))
        return 1
    print(json.dumps(result, ensure_ascii=True, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())
