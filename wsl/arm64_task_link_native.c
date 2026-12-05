/* Optional CPython acceleration for the read-only part of Link.sweep. */
#define PY_SSIZE_T_CLEAN
#include <Python.h>

static PyObject *link_key, *urefs_key, *once_key, *transit_key, *zero;

static int positive(PyObject *port, PyObject *key, int required) {
    PyObject *value = PyDict_GetItemWithError(port, key);
    if (!value) {
        if (PyErr_Occurred()) return -1;
        if (required) { PyErr_SetObject(PyExc_KeyError, key); return -1; }
        return 0;
    }
    if (!PyLong_CheckExact(value)) return -2;
    return PyObject_RichCompareBool(value, zero, Py_GT);
}

static PyObject *sweep_candidates(PyObject *module, PyObject *args) {
    PyObject *proxies, *ports, *owner;
    if (!PyArg_ParseTuple(args, "OOO:sweep_candidates", &proxies, &ports, &owner)) return NULL;
    if (!PyDict_CheckExact(proxies) || !PyDict_CheckExact(ports)) {
        Py_RETURN_NONE;
    }
    PyObject *remote, *name;
    Py_ssize_t position = 0;
    while (PyDict_Next(proxies, &position, &remote, &name)) {
        if (!PyLong_CheckExact(remote) || !PyLong_CheckExact(name)) Py_RETURN_NONE;
        PyObject *port = PyDict_GetItemWithError(ports, name);
        if (!port && PyErr_Occurred()) goto error;
        if (port && port != Py_None) {
            if (!PyDict_CheckExact(port)) {
                Py_RETURN_NONE;
            }
            PyObject *link = PyDict_GetItemWithError(port, link_key);
            if (!link && PyErr_Occurred()) goto error;
            if (link == owner) {
                int held = positive(port, urefs_key, 1);
                if (held == -2) Py_RETURN_NONE;
                if (held < 0) goto error;
                if (held) continue;
                held = positive(port, once_key, 0);
                if (held == -2) Py_RETURN_NONE;
                if (held < 0) goto error;
                if (held) continue;
                held = positive(port, transit_key, 0);
                if (held == -2) Py_RETURN_NONE;
                if (held < 0) goto error;
                if (held) continue;
            }
        }
        Py_RETURN_TRUE;
    }
    Py_RETURN_FALSE;
error:
    return NULL;
}

static PyMethodDef methods[] = {
    {"sweep_candidates", sweep_candidates, METH_VARARGS, "Whether an ordinary Python disposal pass is needed; None uses its fallback."},
    {NULL, NULL, 0, NULL}
};
static struct PyModuleDef definition = {PyModuleDef_HEAD_INIT, "arm64_task_link_native", NULL, -1, methods};
PyMODINIT_FUNC PyInit_arm64_task_link_native(void) {
    link_key = PyUnicode_InternFromString("link");
    urefs_key = PyUnicode_InternFromString("urefs");
    once_key = PyUnicode_InternFromString("send_once");
    transit_key = PyUnicode_InternFromString("transit_refs");
    zero = PyLong_FromLong(0);
    if (!link_key || !urefs_key || !once_key || !transit_key || !zero) return NULL;
    return PyModule_Create(&definition);
}
