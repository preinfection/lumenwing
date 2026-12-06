"""Write raw sourcekitd requests (the YAML form sourcekit-lsp's own log prints) for sample.swift: diagnostics and code completion.
Usage: make_requests.py GUEST_DIR SDK OUT_DIR"""
import json,sys
folder,sdk,out=sys.argv[1:4];f=f'{folder}/sample.swift'
text=open(sys.argv[0].rsplit('/',1)[0]+'/sample.swift').read()
args=json.dumps([f,'-sdk',sdk,'-target','arm64-apple-macos15.0','-working-directory',folder])
offset=text.index('names.)')+6
open(f'{out}/req-diagnostics.yaml','w').write(f'{{\n  key.request: source.request.diagnostics,\n  key.sourcefile: "{f}",\n  key.compilerargs: {args}\n}}\n')
open(f'{out}/req-complete.yaml','w').write(f'{{\n  key.request: source.request.codecomplete,\n  key.sourcefile: "{f}",\n  key.offset: {offset},\n  key.compilerargs: {args}\n}}\n')
print('ok')
