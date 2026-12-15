"""Apply explicit runtime choices after a live harness's historical defaults."""


def select_runtime(environment):
    result=dict(environment)
    backend=result.get('LUMENWING_DYNARMIC_BACKEND_DIRECTORY')
    if backend:
        result['LIBUNICORN_PATH']=backend
        result['LUMENWING_TEST_UNICORN']=backend
    if result.get('LUMENWING_CACHE_PRIVATE_CHUNKS')=='1':
        result.pop('LUMENWING_CACHE_MAP_WHOLE',None)
    quantum=result.get('LUMENWING_NATIVE_QUANTUM_LIBRARY')
    if quantum:result['LUMENWING_NATIVE_QUANTUM']=quantum
    return result
