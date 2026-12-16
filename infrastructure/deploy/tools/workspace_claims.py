"""Cooperative ownership of known project writes. Scope is a task instance, never a clock."""
import os
from pathlib import Path

from resource_manager import singleton
from workspace_layout import child,direct,read,write
from workspace_task import session_id


def reserve(layout,session,paths,*,task=None,release=False):
    state=layout.paths['state']
    ledger=child(state,'write-claims.json')
    owner=session_id(session)
    with singleton('writes-'+layout.project):
        records={}
        done=set()
        for path in direct(state/'tasks').glob('*.json'):
            try:
                row=read(path)
            except (ValueError,OSError):
                continue
            if not isinstance(row,dict) or row.get('project')!=layout.project or not row.get('instance'):
                continue
            if row.get('phase')=='done':
                done.add(row['instance'])
            else:
                records[row['instance']]=row
        claims=read(ledger) if ledger.exists() else {}
        claims={path:who for path,who in claims.items() if who not in done}
        changes={}
        for target in paths:
            physical=Path(target).resolve()
            roles=[(r,layout.paths[r]) for r in layout.repos]
            roles.extend((row['worktreeRole'],Path(row['checkout']['path'])) for row in records.values()
                         if row.get('checkout',{}).get('path'))
            hits=[(r,base) for r,base in roles if physical.is_relative_to(base)]
            if not hits:
                if task:
                    raise ValueError('Claim a project file')
                continue
            role,base=max(hits,key=lambda pair:len(pair[1].parts))
            name=os.path.normcase(str(physical))
            prior=claims.get(name)
            if prior and prior not in records:
                raise ValueError('Recover the missing task before reusing its file')
            if prior and records[prior]['owner']!=owner:
                raise ValueError('Shared path held by task '+records[prior]['id']+
                                 '. Coordinate release or use an isolated worktree: '+str(physical))
            eligible=[i for i,row in records.items() if row['owner']==owner and row['phase']=='active'
                      and (task is None or row['id']==task)
                      and (role=='journal' or role in row['products'])]
            if not eligible and task:
                raise ValueError('Select an active task owning the product')
            if prior and task and prior not in eligible:
                raise ValueError('Release from the owning task first')
            if release:
                if not task or prior not in eligible:
                    raise ValueError('Only the holding task can release a file')
                del claims[name]
            elif not prior and eligible:
                changes[name]=sorted(eligible)[0]
        claims.update(changes)
        if ledger.exists() or changes:
            write(ledger,claims)
        return {name:records[i]['id'] for name,i in claims.items() if i in records and records[i]['owner']==owner}
