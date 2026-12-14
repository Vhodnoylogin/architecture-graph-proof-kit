"""Deploy, inspect and run a configured workspace. All operations are local."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

from local_execution import require_local_execution
from workspace_layout import Layout, read
from workspace_monitor import report
from workspace_storage import release_view, trim_cache
from workspace_task import Task


def command(args):
    require_local_execution()
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--manifest',type=Path,required=True)
    cli.add_argument('--machine',type=Path,required=True)
    cli.add_argument('--session',default=os.getenv('CODEX_THREAD_ID'))
    cli.add_argument('--task')
    cli.add_argument('--apply',action='store_true')
    cli.add_argument('--input',type=Path)
    cli.add_argument('operation',choices=['deploy','audit','activate','start','resume','status','register','run','resource','recheck','checkpoint','end',
                                         'monitor','cache','fold'])
    opts = cli.parse_args(args)
    layout = Layout(read(opts.manifest.absolute()),read(opts.machine.absolute()))
    op = opts.operation
    spec = read(opts.input.absolute()) if opts.input else {}
    if op == 'deploy':
        return layout.deploy() if opts.apply else layout.paths
    if op == 'audit':
        return layout.audit()
    if op == 'activate':
        return layout.activate(spec) if opts.apply else layout.audit()
    if op == 'monitor':
        return report(layout,opts.session)
    if op == 'cache':
        return trim_cache(layout,apply=opts.apply,**spec)
    if op == 'fold':
        return release_view(spec['releases'],layout.manifest.get('retention',{}).get('releases',3),
                            spec.get('protected',[]))
    task = Task(layout,opts.task,opts.session)
    if op == 'start':
        return task.start(**spec)
    if op == 'recheck':
        return task.recheck()
    if op == 'resume':
        return task.resume(**spec)
    if op == 'status':
        return task.load()
    if op == 'register':
        return task.register(**spec)
    if op == 'resource':
        return task.resource(**spec)
    if op == 'checkpoint':
        from workspace_checkpoint import checkpoint
        return checkpoint(task,spec)
    if op == 'run':
        return dict(returnCode=task.execute(**spec))
    return task.end(spec,apply=opts.apply)


if __name__ == '__main__':
    try:
        result = command(sys.argv[1:])
        print(json.dumps(result,default=str))
        if isinstance(result,dict) and result.get('returnCode'):
            sys.exit(result['returnCode'])
    except (OSError,ValueError,RuntimeError,TypeError,KeyError,subprocess.SubprocessError) as exc:
        print(json.dumps(dict(status='pending',detail=str(exc))),file=sys.stderr)
        sys.exit(1)
