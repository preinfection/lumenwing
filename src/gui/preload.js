'use strict';
const { contextBridge, ipcRenderer, webUtils } = require('electron');

contextBridge.exposeInMainWorld('macrun', {
  convert: (file) => ipcRenderer.invoke('convert', file),
  pathOf: (f) => webUtils.getPathForFile(f),
  open: () => ipcRenderer.invoke('open'),
  shortcut: (name) => ipcRenderer.invoke('shortcut', name),
  folder: () => ipcRenderer.invoke('folder'),
  choose: () => ipcRenderer.invoke('choose'),
  installed: () => ipcRenderer.invoke('installed'),
  launchInstalled: (n) => ipcRenderer.invoke('launchInstalled', n),
  removeInstalled: (n) => ipcRenderer.invoke('removeInstalled', n),
  appMenu: (n) => ipcRenderer.invoke('appMenu', n),
  onShelfChanged: (fn) => ipcRenderer.on('shelfChanged', fn),
  winget: (id) => ipcRenderer.invoke('winget', id),
  setupDarling: () => ipcRenderer.invoke('setupDarling'),
  argFile: () => ipcRenderer.invoke('argFile'),
  snap: (tag) => ipcRenderer.invoke('snap', tag),
  onOpenFile: (fn) => ipcRenderer.on('openFile', (e, f) => fn(f)),
  onLog: (fn) => ipcRenderer.on('log', (e, d) => fn(d)),
});
