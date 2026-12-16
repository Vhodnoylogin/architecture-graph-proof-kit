import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'infrastructure/deploy/tools'))
import product_cpp_oracle as cpp
from product_test_efficacy import _native_command

header = '''#pragma once
#include <vector>
using Bytes = std::vector<unsigned char>;
void enter_lock();
void leave_lock();
Bytes read_bytes(int);
Bytes adapter(int,int);
'''
src = '''#include "read api.h"
Bytes adapter(int key,int allow){
 if (!allow) return {};
 enter_lock();
 auto x=read_bytes(key);
 leave_lock();
 return x;
}
'''
policy=dict(profile=cpp.READ_PROFILE,native=dict(header='read api.h',sources=['read.cpp'],parameters=['int','int']),
    cases=[dict(args=[x,y],expected=1,violating=0) for x,y in [(1,0),(2,1),(3,1)]],
    payloads=[[1],[],[0,255]])
spec=dict(id='test-read',functions=['read-function'],target='read-contract',obligation='read-obligation',
          efficacy=policy,locator=dict(path='tests/test.cpp',symbol='main'))


def main(compiler):
    cpp.validate_read(policy)
    binding=dict(path=str(compiler),sha256=hashlib.sha256(compiler.read_bytes()).hexdigest())
    cmd=_native_command(spec,binding)
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)
        (root/'read api.h').write_text(header)
        (root/'tests').mkdir()
        (root/'tests/test.cpp').write_text(cpp.template(spec,dict(symbol='adapter'))[0])
        from importlib import import_module
        from product_test_efficacy import bind
        from product_source_graph import _architecture_sources
        from workspace_layout import git
        git(root,'init','-q')
        git(root,'-c','user.name=Example','-c','user.email=test@example.invalid','commit','--allow-empty','-qm','base')
        (root/'read.cpp').write_text(src)
        git(root,'add','.')
        tree=git(root,'write-tree')
        checkout=import_module('product-gate').Checkout(root)
        topology=dict(nodes=[dict(id='read-function',kind='function',locator=dict(path='read.cpp',symbol='adapter')),
                             dict(id='read-contract',kind='requirement')],
                      judgments=[dict(id='function-claim',node='read-function',premises=[]),
                                 dict(id='target-claim',node='read-contract',premises=['function-claim'],
                                      obligation='read-obligation')])
        plan=dict(version=4,architecture=dict(topology=topology),models=[dict(obligation='read-obligation')],tests=[spec])
        _architecture_sources(checkout,'HEAD',tree,plan,['read.cpp','read api.h','tests/test.cpp'])
        assert len(bind(checkout,tree,spec,topology)['nativeSources'])==3
        print('PASS staged source and ABI header')
        from product_test_efficacy import run as verify, validate_run
        from product_test_run import execute_snapshot
        from copy import deepcopy
        git(root,'-c','user.name=Example','-c','user.email=test@example.invalid','commit','-qm','adapter')
        commit=checkout.head()
        # Unit fixture for compiler integration only. No solver credit from this stub.
        proof=dict(definitionSha256=bind(checkout,commit,spec,topology)['definitionSha256'],
                   status='proved-model',profile=cpp.READ_PROFILE)
        with tempfile.TemporaryDirectory() as logs:
            _,receipt=verify(checkout,commit,spec,topology,proof,logs,
                             execute_snapshot=execute_snapshot,compiler=binding)
            validate_run(spec,bind(checkout,commit,spec,topology),proof,commit,receipt)
            print('PASS exact Git AST',receipt['compilerAst']['definition'])
            damaged=deepcopy(receipt)
            import json
            damaged['compilerAst']['definition']['body']+=1
            forged=(json.dumps(damaged['compilerAst']['definition'],sort_keys=True)+'\n').encode()
            damaged['compilerAst']['process']['stdoutSha256']=hashlib.sha256(forged).hexdigest()
            try:
                validate_run(spec,receipt['binding'],proof,commit,damaged)
            except ValueError as error:
                assert 'AST' in str(error)
                print('PASS altered AST rejected')
            else:
                raise AssertionError('shifted body accepted')
        def run(label,text,expected):
            (root/'read.cpp').write_bytes(text.encode())
            r=subprocess.run(cmd,cwd=root,capture_output=True)
            marker='AGPK_EFFICACY_ASSERTION:'+str(expected) if expected is not None else 'AGPK_EFFICACY_TEST_COMPLETED'
            if r.returncode!=(86 if expected is not None else 0) or r.stdout.decode().strip()!=marker:
                raise AssertionError((label,r.returncode,r.stderr,r.stdout))
            print('PASS',label)
        run('original',src,None)
        for i,m in enumerate(cpp.read_controls(src.encode(),'adapter',policy['cases'])):
            run('targeted '+str(i),m.decode(),i)
        run('double',src.replace('auto x=', 'read_bytes(key); auto x='),1)
        run('wrong id',src.replace('read_bytes(key)','read_bytes(42)'),1)
        run('refusal',src.replace('return {};','return read_bytes(key);'),0)
        run('unlocked',src.replace('enter_lock();',''),1)
        run('same length',src.replace('return x;', 'if(!x.empty()) x[0]++; return x;'),2)
        dead=src+'Bytes unused(int key,int allow){return {};}'
        run('unused control survives',cpp.read_controls(dead.encode(),'unused',policy['cases'])[0].decode(),None)


if __name__=='__main__':
    main(Path(sys.argv[1]))
