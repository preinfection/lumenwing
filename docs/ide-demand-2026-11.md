# IDE Trinity Stubbing Demand Manifest (Verified)

## Context
Xcode 27.2 PrivateFrameworks:
- IDEFoundation.framework
- IDEKit.framework
- DNTDocumentationSupport.framework

## Priority Classes & Functionality
### IDEFoundation
- `IDEWorkspace`: `init`, `workspacePath`, `index`, `fileReferences`
- `IDEWorkspaceDocument`: `init`, `documentURL`, `isDirty`
- `IDEIndex`: `init`, `query`, `collection`
- `IDEFileReference`: `init`, `path`, `isGroup`

### IDEKit
- `IDEApplicationController`: `init`, `sharedInstance`, `run`
- `IDEWorkspaceWindowController`: `init`, `window`, `editorArea`
- `IDEEditorArea`: `init`, `currentEditor`

### DNTDocumentationSupport
- `DNTDocumentationSupport`: `init`, `loadDocumentation`

## Verification
- Statically verified against `Xcode.app/Contents/SharedFrameworks` Mach-O exports.
- Prioritized based on startup traces in `macrun-homes/xcode-r91/`.
