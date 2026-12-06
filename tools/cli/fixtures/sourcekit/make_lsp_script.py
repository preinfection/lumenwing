"""Write the LSP session that tools/cli/sourcekit-lsp.sh feeds real sourcekit-lsp: initialize, open sample.swift, ask for a completion
after "names." and for diagnostics, wait for SourceKit, then shut down. Usage: make_lsp_script.py OUT.json GUEST_DIR SDK [WAIT_SECONDS]"""
import json,sys
out,folder,sdk=sys.argv[1:4];wait=float(sys.argv[4]) if len(sys.argv)>4 else 600;settle=float(sys.argv[5]) if len(sys.argv)>5 else 60
uri=f'file://{folder}/sample.swift';text=open(sys.argv[0].rsplit('/',1)[0]+'/sample.swift').read()
line=next(i for i,l in enumerate(text.splitlines()) if 'names.' in l);column=text.splitlines()[line].index('names.')+6
def message(payload):
    body=json.dumps(dict(jsonrpc='2.0',**payload));return f'Content-Length: {len(body.encode())}\r\n\r\n{body}'
steps=[dict(send=message(dict(id=1,method='initialize',params=dict(processId=None,rootUri=f'file://{folder}',
          capabilities=dict(textDocument=dict(completion=dict(),publishDiagnostics=dict(),diagnostic=dict())))))),
       dict(send=message(dict(method='initialized',params={}))),
       dict(send=message(dict(method='textDocument/didOpen',params=dict(textDocument=dict(uri=uri,languageId='swift',version=1,text=text))))),
       dict(wait=settle), # let sourcekit-lsp apply the build settings (it closes and reopens the document, cancelling requests in flight)
       dict(send=message(dict(id=2,method='textDocument/completion',params=dict(textDocument=dict(uri=uri),position=dict(line=line,character=column))))),
       dict(send=message(dict(id=3,method='textDocument/diagnostic',params=dict(textDocument=dict(uri=uri))))),
       dict(wait=wait),
       dict(send=message(dict(id=4,method='shutdown'))),dict(wait=10),dict(send=message(dict(method='exit')))]
json.dump(steps,open(out,'w'),indent=1)
json.dump([dict(directory=folder,file=f'{folder}/sample.swift',arguments=[sdk.split('/Platforms/')[0]+'/Toolchains/XcodeDefault.xctoolchain/usr/bin/swiftc',f'{folder}/sample.swift','-sdk',sdk,'-target','arm64-apple-macos15.0'])],
          open(out.rsplit('/',1)[0]+'/compile_commands.json','w'),indent=1) # beside the session: the folder sourcekit-lsp opens
import os # sourcekit-lsp's own clocks (sourcekitd request 120 s, build settings 500 ms) are made for native speed: when they expire it
# cancels sourcekitd's work ("Request Cancelled"/"Timed out"). User-level config: a workspace .sourcekit-lsp/ is only
# applied after the client answers sourcekit-lsp's "Do you trust the authors" request. Optional 6th argument: the dev home's guest home.
cfg=(sys.argv[6]+'/Library/Application Support/org.swift.sourcekit-lsp' if len(sys.argv)>6 else out.rsplit('/',1)[0]+'/.sourcekit-lsp')
os.makedirs(cfg,exist_ok=True) # (on macOS the user-level file is ~/Library/Application Support/org.swift.sourcekit-lsp/config.json)
json.dump(dict(sourcekitdRequestTimeout=wait,buildSettingsTimeout=int(wait*1000),semanticServiceRestartTimeout=wait),open(cfg+'/config.json','w'),indent=1)
print('wrote',out)
