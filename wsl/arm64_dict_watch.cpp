// CPython dictionary notifications invalidate a read-only negative cache.
// No guest state or service result is stored here. Borrowed dictionary pointers
// are removed by DEALLOCATED notifications; tokens retain no dictionaries.
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <new>
#include <unordered_map>
#include <unordered_set>
#ifndef MACRUN_SOURCE_SHA256
#define MACRUN_SOURCE_SHA256 "unverified"
#endif

#if PY_VERSION_HEX < 0x030C0000 || PY_VERSION_HEX >= 0x030D0000
#error "This optional helper is reviewed for CPython 3.12; use the ordinary scan otherwise"
#endif

struct Token {
    PyObject_HEAD
    std::unordered_set<PyObject*>* dictionaries;
    std::unordered_set<long long>* keys;
    std::unordered_set<PyObject*>* attribute_dictionaries;
    PyObject* filtered_dictionary;
    bool valid;
};
static int watcher_id=-1;
static std::unordered_map<PyObject*,std::unordered_set<Token*>> subscriptions;
static size_t tokens=0;
static PyObject *proxies_key=nullptr,*link_key=nullptr,*urefs_key=nullptr,*once_key=nullptr,*transit_key=nullptr,*zero=nullptr;

static int changed(PyDict_WatchEvent event,PyObject* dictionary,PyObject* key,PyObject*) {
    auto found=subscriptions.find(dictionary);
    if(found==subscriptions.end())return 0;
    for(auto* token:found->second) {
        if(token->attribute_dictionaries->count(dictionary) && (event==PyDict_EVENT_ADDED || event==PyDict_EVENT_MODIFIED || event==PyDict_EVENT_DELETED)) {
            if(key && PyUnicode_CheckExact(key) && PyUnicode_CompareWithASCIIString(key,"proxies")!=0
                    && PyUnicode_CompareWithASCIIString(key,"kernel")!=0 && PyUnicode_CompareWithASCIIString(key,"world")!=0)continue;
        }
        if(token->filtered_dictionary==dictionary && (event==PyDict_EVENT_ADDED || event==PyDict_EVENT_MODIFIED || event==PyDict_EVENT_DELETED)) {
            int overflow=0;
            if(key && PyLong_CheckExact(key)) {
                long long number=PyLong_AsLongLongAndOverflow(key,&overflow);
                if(!overflow && !token->keys->count(number))continue;
            }
        }
        token->valid=false;
        if(event==PyDict_EVENT_DEALLOCATED) {
            token->dictionaries->erase(dictionary);
            token->attribute_dictionaries->erase(dictionary);
            if(token->filtered_dictionary==dictionary)token->filtered_dictionary=nullptr;
        }
    }
    if(event==PyDict_EVENT_DEALLOCATED)subscriptions.erase(found);
    return 0;
}

static void detach(Token* self) {
    self->valid=false;
    self->filtered_dictionary=nullptr;self->keys->clear();self->attribute_dictionaries->clear();
    while(!self->dictionaries->empty()) {
        auto* dictionary=*self->dictionaries->begin();
        self->dictionaries->erase(dictionary);
        auto found=subscriptions.find(dictionary);
        if(found==subscriptions.end())continue;
        found->second.erase(self);
        if(found->second.empty()) {
            subscriptions.erase(found);
            if(watcher_id>=0 && PyDict_Unwatch(watcher_id,dictionary)<0)PyErr_WriteUnraisable(reinterpret_cast<PyObject*>(self));
        }
    }
}

static int attach(Token* self,PyObject* iterable) {
    PyObject* values=PySequence_Fast(iterable,"Expected dictionaries");
    if(!values)return -1;
    for(Py_ssize_t i=0;i<PySequence_Fast_GET_SIZE(values);++i) {
        PyObject* dictionary=PySequence_Fast_GET_ITEM(values,i);
        if(!PyDict_CheckExact(dictionary)) {
            Py_DECREF(values);PyErr_SetString(PyExc_TypeError,"Only exact dictionaries can be watched");return -1;
        }
        if(self->dictionaries->count(dictionary))continue;
        try {
            auto [entry,created]=subscriptions.try_emplace(dictionary);
            if(created && PyDict_Watch(watcher_id,dictionary)<0) {
                subscriptions.erase(entry);Py_DECREF(values);return -1;
            }
            // Insert into the token first, so detach can undo either allocation.
            self->dictionaries->insert(dictionary);
            entry->second.insert(self);
        } catch(const std::bad_alloc&) {
            auto found=subscriptions.find(dictionary);
            if(found!=subscriptions.end() && found->second.empty()) {
                subscriptions.erase(found);
                if(PyDict_Unwatch(watcher_id,dictionary)<0)PyErr_Clear();
            }
            Py_DECREF(values);PyErr_NoMemory();return -1;
        }
    }
    Py_DECREF(values);return 0;
}

static PyObject* token_new(PyTypeObject* type,PyObject*,PyObject*) {
    auto* self=reinterpret_cast<Token*>(type->tp_alloc(type,0));
    if(!self)return nullptr;
    self->valid=false;self->dictionaries=nullptr;self->keys=nullptr;self->attribute_dictionaries=nullptr;self->filtered_dictionary=nullptr;
    try {self->dictionaries=new std::unordered_set<PyObject*>();self->keys=new std::unordered_set<long long>();self->attribute_dictionaries=new std::unordered_set<PyObject*>();}
    catch(const std::bad_alloc&) {delete self->dictionaries;delete self->keys;type->tp_free(reinterpret_cast<PyObject*>(self));return PyErr_NoMemory();}
    ++tokens;return reinterpret_cast<PyObject*>(self);
}
static void token_dealloc(Token* self) {
    detach(self);delete self->dictionaries;delete self->keys;delete self->attribute_dictionaries;--tokens;
    Py_TYPE(self)->tp_free(reinterpret_cast<PyObject*>(self));
}
static PyObject* token_reset(Token* self,PyObject* values) {
    detach(self);
    if(watcher_id<0)Py_RETURN_FALSE;
    self->valid=true;
    if(attach(self,values)<0){detach(self);return nullptr;}
    Py_RETURN_TRUE;
}
static PyObject* token_extend(Token* self,PyObject* values) {
    if(watcher_id<0)Py_RETURN_FALSE;
    if(attach(self,values)<0){detach(self);return nullptr;}
    Py_RETURN_TRUE;
}
static PyObject* token_rearm(Token* self,PyObject*) {
    self->valid=watcher_id>=0;return PyBool_FromLong(self->valid);
}
static PyObject* token_reset_keys(Token* self,PyObject* args) {
    PyObject *dictionary,*iterable;
    if(!PyArg_ParseTuple(args,"OO:reset_keys",&dictionary,&iterable))return nullptr;
    detach(self);
    if(watcher_id<0)Py_RETURN_FALSE;
    if(!PyDict_CheckExact(dictionary)){PyErr_SetString(PyExc_TypeError,"Expected exact dictionary");return nullptr;}
    PyObject* values=PySequence_Fast(iterable,"Expected integer keys");
    if(!values)return nullptr;
    try {
        for(Py_ssize_t i=0;i<PySequence_Fast_GET_SIZE(values);++i) {
            PyObject* key=PySequence_Fast_GET_ITEM(values,i);int overflow=0;
            if(!PyLong_CheckExact(key)){PyErr_SetString(PyExc_TypeError,"Expected exact integer keys");Py_DECREF(values);return nullptr;}
            long long number=PyLong_AsLongLongAndOverflow(key,&overflow);
            if(overflow){PyErr_SetString(PyExc_TypeError,"Key outside native cache range");Py_DECREF(values);return nullptr;}
            self->keys->insert(number);
        }
    } catch(const std::bad_alloc&) {Py_DECREF(values);PyErr_NoMemory();return nullptr;}
    Py_DECREF(values);
    PyObject* dictionaries=PyTuple_Pack(1,dictionary);
    if(!dictionaries)return nullptr;
    self->filtered_dictionary=dictionary;self->valid=true;
    int result=attach(self,dictionaries);Py_DECREF(dictionaries);
    if(result<0){detach(self);return nullptr;}
    Py_RETURN_TRUE;
}
static PyObject* token_reset_attributes(Token* self,PyObject* iterable) {
    detach(self);if(watcher_id<0)Py_RETURN_FALSE;
    PyObject* values=PySequence_Fast(iterable,"Expected instance dictionaries");if(!values)return nullptr;
    try {
        for(Py_ssize_t i=0;i<PySequence_Fast_GET_SIZE(values);++i)self->attribute_dictionaries->insert(PySequence_Fast_GET_ITEM(values,i));
    } catch(const std::bad_alloc&) {Py_DECREF(values);PyErr_NoMemory();return nullptr;}
    self->valid=true;int result=attach(self,values);Py_DECREF(values);
    if(result<0){detach(self);return nullptr;}Py_RETURN_TRUE;
}
static PyObject* token_clear(Token* self,PyObject*) {detach(self);Py_RETURN_NONE;}
static PyObject* token_unchanged(Token* self,void*) {return PyBool_FromLong(self->valid);}
static PyMethodDef token_methods[]={
    {"reset",reinterpret_cast<PyCFunction>(token_reset),METH_O,nullptr},
    {"extend",reinterpret_cast<PyCFunction>(token_extend),METH_O,nullptr},
    {"reset_keys",reinterpret_cast<PyCFunction>(token_reset_keys),METH_VARARGS,nullptr},
    {"reset_attributes",reinterpret_cast<PyCFunction>(token_reset_attributes),METH_O,nullptr},
    {"rearm",reinterpret_cast<PyCFunction>(token_rearm),METH_NOARGS,nullptr},
    {"clear",reinterpret_cast<PyCFunction>(token_clear),METH_NOARGS,nullptr},
    {nullptr,nullptr,0,nullptr}
};
static PyGetSetDef token_fields[]={
    {"unchanged",reinterpret_cast<getter>(token_unchanged),nullptr,nullptr,nullptr},
    {nullptr,nullptr,nullptr,nullptr,nullptr}
};
static PyTypeObject token_type={PyVarObject_HEAD_INIT(nullptr,0)};
struct Group {PyObject_HEAD Token* items[3];};
static PyObject* group_new(PyTypeObject* type,PyObject* args,PyObject*) {
    PyObject *a,*b,*c;
    if(!PyArg_ParseTuple(args,"OOO:Group",&a,&b,&c))return nullptr;
    if(Py_TYPE(a)!=&token_type || Py_TYPE(b)!=&token_type || Py_TYPE(c)!=&token_type) {
        PyErr_SetString(PyExc_TypeError,"Group requires three native tokens");return nullptr;
    }
    auto* self=reinterpret_cast<Group*>(type->tp_alloc(type,0));if(!self)return nullptr;
    self->items[0]=reinterpret_cast<Token*>(Py_NewRef(a));self->items[1]=reinterpret_cast<Token*>(Py_NewRef(b));self->items[2]=reinterpret_cast<Token*>(Py_NewRef(c));
    return reinterpret_cast<PyObject*>(self);
}
static void group_dealloc(Group* self) {
    for(auto* token:self->items)Py_DECREF(token);
    Py_TYPE(self)->tp_free(reinterpret_cast<PyObject*>(self));
}
static PyObject* group_unchanged(Group* self,void*) {
    return PyBool_FromLong(self->items[0]->valid && self->items[1]->valid && self->items[2]->valid);
}
static PyGetSetDef group_fields[]={{"unchanged",reinterpret_cast<getter>(group_unchanged),nullptr,nullptr,nullptr},{nullptr,nullptr,nullptr,nullptr,nullptr}};
static PyTypeObject group_type={PyVarObject_HEAD_INIT(nullptr,0)};

static int positive(PyObject* dictionary,PyObject* key,int required) {
    PyObject* value=PyDict_GetItemWithError(dictionary,key);
    if(!value)return required || PyErr_Occurred() ? -1 : 0;
    if(!PyLong_CheckExact(value))return -1;
    return PyObject_RichCompareBool(value,zero,Py_GT);
}
static PyObject* all_held(PyObject*,PyObject* args) {
    PyObject *links,*ports;
    if(!PyArg_ParseTuple(args,"OO:all_held",&links,&ports))return nullptr;
    if(!PyList_CheckExact(links) || !PyDict_CheckExact(ports))Py_RETURN_FALSE;
    for(Py_ssize_t i=0;i<PyList_GET_SIZE(links);++i) {
        PyObject* owner=PyList_GET_ITEM(links,i);
        PyObject* proxies=PyObject_GetAttr(owner,proxies_key);
        if(!proxies)return nullptr;
        if(!PyDict_CheckExact(proxies)){Py_DECREF(proxies);Py_RETURN_FALSE;}
        Py_ssize_t position=0;PyObject *remote,*name;
        while(PyDict_Next(proxies,&position,&remote,&name)) {
            if(!PyLong_CheckExact(name)){Py_DECREF(proxies);Py_RETURN_FALSE;}
            PyObject* port=PyDict_GetItemWithError(ports,name);
            if(!port && PyErr_Occurred()){Py_DECREF(proxies);return nullptr;}
            if(!port || !PyDict_CheckExact(port) || PyDict_GetItemWithError(port,link_key)!=owner) {
                Py_DECREF(proxies);if(PyErr_Occurred())return nullptr;Py_RETURN_FALSE;
            }
            int held=positive(port,urefs_key,1);
            if(held==0)held=positive(port,once_key,0);
            if(held==0)held=positive(port,transit_key,0);
            if(held<=0){Py_DECREF(proxies);if(PyErr_Occurred())return nullptr;Py_RETURN_FALSE;}
        }
        Py_DECREF(proxies);
    }
    Py_RETURN_TRUE;
}
static PyObject* stats(PyObject*,PyObject*) {
    size_t count=0;for(auto& [_,subscribers]:subscriptions)count+=subscribers.size();
    return Py_BuildValue("{s:n,s:n,s:n}","tokens",Py_ssize_t(tokens),"dictionaries",Py_ssize_t(subscriptions.size()),"subscriptions",Py_ssize_t(count));
}
static PyMethodDef methods[]={{"stats",stats,METH_NOARGS,nullptr},{"all_held",all_held,METH_VARARGS,nullptr},{nullptr,nullptr,0,nullptr}};
static void module_free(void*) {
    for(auto& [_,subscribers]:subscriptions)for(auto* token:subscribers) {
        token->valid=false;token->dictionaries->clear();token->attribute_dictionaries->clear();
    }
    if(watcher_id>=0)PyDict_ClearWatcher(watcher_id);
    watcher_id=-1;subscriptions.clear();
    Py_CLEAR(proxies_key);Py_CLEAR(link_key);Py_CLEAR(urefs_key);Py_CLEAR(once_key);Py_CLEAR(transit_key);Py_CLEAR(zero);
}
static PyModuleDef module={PyModuleDef_HEAD_INIT,"arm64_dict_watch",nullptr,-1,methods,nullptr,nullptr,nullptr,module_free};
PyMODINIT_FUNC PyInit_arm64_dict_watch() {
    if(PyInterpreterState_Get()!=PyInterpreterState_Main()) {
        PyErr_SetString(PyExc_ImportError,"Dictionary scan cache is limited to the main interpreter");return nullptr;
    }
    watcher_id=PyDict_AddWatcher(changed);
    if(watcher_id<0) {
        PyErr_Clear();PyErr_SetString(PyExc_ImportError,"No dictionary watcher slot; retain the ordinary scan");return nullptr;
    }
    token_type.tp_name="arm64_dict_watch.Token";token_type.tp_basicsize=sizeof(Token);
    token_type.tp_flags=Py_TPFLAGS_DEFAULT;token_type.tp_new=token_new;
    token_type.tp_dealloc=reinterpret_cast<destructor>(token_dealloc);
    token_type.tp_methods=token_methods;token_type.tp_getset=token_fields;
    if(PyType_Ready(&token_type)<0){PyDict_ClearWatcher(watcher_id);watcher_id=-1;return nullptr;}
    group_type.tp_name="arm64_dict_watch.Group";group_type.tp_basicsize=sizeof(Group);
    group_type.tp_flags=Py_TPFLAGS_DEFAULT;group_type.tp_new=group_new;
    group_type.tp_dealloc=reinterpret_cast<destructor>(group_dealloc);group_type.tp_getset=group_fields;
    if(PyType_Ready(&group_type)<0){PyDict_ClearWatcher(watcher_id);watcher_id=-1;return nullptr;}
    proxies_key=PyUnicode_InternFromString("proxies");link_key=PyUnicode_InternFromString("link");
    urefs_key=PyUnicode_InternFromString("urefs");once_key=PyUnicode_InternFromString("send_once");
    transit_key=PyUnicode_InternFromString("transit_refs");zero=PyLong_FromLong(0);
    if(!proxies_key || !link_key || !urefs_key || !once_key || !transit_key || !zero) {
        PyDict_ClearWatcher(watcher_id);watcher_id=-1;return nullptr;
    }
    PyObject* result=PyModule_Create(&module);
    if(!result){PyDict_ClearWatcher(watcher_id);watcher_id=-1;return nullptr;}
    if(PyModule_AddObjectRef(result,"Token",reinterpret_cast<PyObject*>(&token_type))<0){Py_DECREF(result);return nullptr;}
    if(PyModule_AddObjectRef(result,"Group",reinterpret_cast<PyObject*>(&group_type))<0){Py_DECREF(result);return nullptr;}
    if(PyModule_AddIntConstant(result,"ABI_VERSION",1)<0 || PyModule_AddStringConstant(result,"source_sha256",MACRUN_SOURCE_SHA256)<0){Py_DECREF(result);return nullptr;}
    return result;
}
