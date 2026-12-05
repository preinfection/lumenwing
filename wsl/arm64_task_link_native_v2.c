/* Iterate a snapshot lazily, rechecking counts after each Python disposal. */
#define PY_SSIZE_T_CLEAN
#include <Python.h>

static PyObject *ports_key, *link_key, *urefs_key, *once_key, *transit_key, *zero;
typedef struct {
    PyObject_HEAD
    PyObject *items, *kernel, *owner;
    Py_ssize_t position;
} SweepIterator;

static void sweep_dealloc(SweepIterator *self) {
    Py_XDECREF(self->items); Py_XDECREF(self->kernel); Py_XDECREF(self->owner);
    Py_TYPE(self)->tp_free((PyObject *)self);
}

/* -2 means the ordinary Python body must interpret this entry. */
static int positive(PyObject *port, PyObject *key, int required) {
    PyObject *value = PyDict_GetItemWithError(port, key);
    if (!value) {
        if (PyErr_Occurred()) return -1;
        return required ? -2 : 0;
    }
    if (!PyLong_CheckExact(value)) return -2;
    return PyObject_RichCompareBool(value, zero, Py_GT);
}

static PyObject *sweep_next(SweepIterator *self) {
    while (self->position < PyList_GET_SIZE(self->items)) {
        PyObject *item = PyList_GET_ITEM(self->items, self->position++);
        if (!PyTuple_CheckExact(item) || PyTuple_GET_SIZE(item) != 2) return Py_NewRef(item);
        PyObject *name = PyTuple_GET_ITEM(item, 1);
        if (!PyLong_CheckExact(name)) return Py_NewRef(item);
        PyObject *ports = PyObject_GetAttr(self->kernel, ports_key);
        if (!ports) return NULL;
        if (!PyDict_CheckExact(ports)) { Py_DECREF(ports); return Py_NewRef(item); }
        PyObject *port = PyDict_GetItemWithError(ports, name);
        if (!port && PyErr_Occurred()) { Py_DECREF(ports); return NULL; }
        if (!port || !PyDict_CheckExact(port)) { Py_DECREF(ports); return Py_NewRef(item); }
        PyObject *link = PyDict_GetItemWithError(port, link_key);
        if (!link && PyErr_Occurred()) { Py_DECREF(ports); return NULL; }
        if (link != self->owner) { Py_DECREF(ports); return Py_NewRef(item); }
        int held = positive(port, urefs_key, 1);
        if (held == 0) held = positive(port, once_key, 0);
        if (held == 0) held = positive(port, transit_key, 0);
        Py_DECREF(ports);
        if (held == -1) return NULL;
        if (held <= 0) return Py_NewRef(item);
    }
    return NULL;
}

static PyTypeObject SweepIteratorType = {
    PyVarObject_HEAD_INIT(NULL, 0)
    .tp_name = "arm64_task_link_native_v2.SweepIterator",
    .tp_basicsize = sizeof(SweepIterator),
    .tp_dealloc = (destructor)sweep_dealloc,
    .tp_flags = Py_TPFLAGS_DEFAULT,
    .tp_iter = PyObject_SelfIter,
    .tp_iternext = (iternextfunc)sweep_next,
};

static PyObject *sweep_iter(PyObject *module, PyObject *args) {
    PyObject *proxies, *kernel, *owner;
    if (!PyArg_ParseTuple(args, "OOO:sweep_iter", &proxies, &kernel, &owner)) return NULL;
    if (PyDict_CheckExact(proxies)) {
        PyObject *ports = PyObject_GetAttr(kernel, ports_key);
        if (!ports) return NULL;
        if (PyDict_CheckExact(ports)) {
            Py_ssize_t position = 0;
            PyObject *remote, *name;
            int needed = 0;
            while (PyDict_Next(proxies, &position, &remote, &name)) {
                if (!PyLong_CheckExact(name)) { needed = 1; break; }
                PyObject *port = PyDict_GetItemWithError(ports, name);
                if (!port && PyErr_Occurred()) { Py_DECREF(ports); return NULL; }
                if (!port || !PyDict_CheckExact(port)) { needed = 1; break; }
                PyObject *link = PyDict_GetItemWithError(port, link_key);
                if (!link && PyErr_Occurred()) { Py_DECREF(ports); return NULL; }
                if (link != owner) { needed = 1; break; }
                int held = positive(port, urefs_key, 1);
                if (held == 0) held = positive(port, once_key, 0);
                if (held == 0) held = positive(port, transit_key, 0);
                if (held == -1) { Py_DECREF(ports); return NULL; }
                if (held <= 0) { needed = 1; break; }
            }
            Py_DECREF(ports);
            if (!needed) Py_RETURN_NONE;
        } else Py_DECREF(ports);
    }
    PyObject *items;
    if (PyDict_CheckExact(proxies)) items = PyDict_Items(proxies);
    else {
        PyObject *view = PyObject_CallMethod(proxies, "items", NULL);
        if (!view) return NULL;
        items = PySequence_List(view); Py_DECREF(view);
    }
    if (!items) return NULL;
    SweepIterator *result = PyObject_New(SweepIterator, &SweepIteratorType);
    if (!result) { Py_DECREF(items); return NULL; }
    result->items = items; result->kernel = Py_NewRef(kernel); result->owner = Py_NewRef(owner);
    result->position = 0;
    return (PyObject *)result;
}

static PyMethodDef methods[] = {
    {"sweep_iter", sweep_iter, METH_VARARGS, "Lazily yield proxies that need the original Python disposal body."},
    {NULL, NULL, 0, NULL}
};
static struct PyModuleDef definition = {PyModuleDef_HEAD_INIT, "arm64_task_link_native_v2", NULL, -1, methods};
PyMODINIT_FUNC PyInit_arm64_task_link_native_v2(void) {
    ports_key = PyUnicode_InternFromString("ports"); link_key = PyUnicode_InternFromString("link");
    urefs_key = PyUnicode_InternFromString("urefs"); once_key = PyUnicode_InternFromString("send_once");
    transit_key = PyUnicode_InternFromString("transit_refs"); zero = PyLong_FromLong(0);
    if (!ports_key || !link_key || !urefs_key || !once_key || !transit_key || !zero) return NULL;
    if (PyType_Ready(&SweepIteratorType) < 0) return NULL;
    return PyModule_Create(&definition);
}
