"""Actual native image loading and existing process tests on the shared CPU."""
import contextlib,importlib.util,io,json,os,sys,unittest
from pathlib import Path
from provider_adapter_test import main
from shared_client import SharedClient

STAGE=Path(os.environ['LUMENWING_SHARED_LOADER_STAGE'])
def load(name,path):
    spec=importlib.util.spec_from_file_location(name,path);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module
def exercise(directory):
    control=SharedClient(directory);old=os.environ.get('LUMENWING_SHARED_CPU_DIR');os.environ['LUMENWING_SHARED_CPU_DIR']=directory;fillers=[]
    try:
        if os.environ.get('LUMENWING_TEST_HIGH_HOST_FDS')=='1':
            while not fillers or fillers[-1]<1100:fillers.append(os.open('/dev/null',os.O_RDONLY|os.O_CLOEXEC))
        baseline=control.op('stats')['contexts'];assert baseline==0
        native=load('actual_native_loader_test',STAGE/'tests/arm64-native-runtime-test.py');records=[];original=native.runtime.run_image
        def observed(*args,**kwargs):
            try:result=original(*args,**kwargs)
            except BaseException as error:
                trace=error.__traceback__;allocation=[]
                while trace is not None:
                    if trace.tb_frame.f_code.co_name in ('_map_backing','map_region','map_anonymous','allocate'):
                        values={key:value for key,value in trace.tb_frame.f_locals.items() if key in ('address','requested','size','span','protection','max_protection') and type(value) is int}
                        allocation.append(dict(function=trace.tb_frame.f_code.co_name,values=values))
                    trace=trace.tb_next
                if allocation:error.add_note('Actual native allocation evidence: '+json.dumps(allocation))
                raise
            records.append(dict(exitCode=result.get('exitCode'),nativeInitializerCallbacks=[item for item in result.get('guestCallbacks',[]) if 'initializer' in item.get('label','')],mappedCacheBytes=result.get('mappedCacheBytes'),nativeTLV=result.get('nativeTLV'),cpuPageSize=result.get('cpuPageSize'),tcgDyldCalls=result.get('tcgDyldCalls')))
            return result
        native.runtime.run_image=observed
        stream=io.StringIO();result=unittest.TextTestRunner(stream=stream,verbosity=2).run(native.NativeRuntimeTests('test_real_libsystem_initializer_runs_first_and_main_returns'))
        assert result.wasSuccessful(),stream.getvalue()
        assert control.op('stats')['contexts']==baseline,'Completed native image retained its owned CPU context'
        spawn=load('actual_native_spawn_test',STAGE/'tests/arm64-spawn-test.py');spawn_records=[];original_spawn=spawn.run
        def observed_spawn(*args,**kwargs):
            result=original_spawn(*args,**kwargs)
            spawn_records.append(dict(exitCode=result.get('exitCode'),children=result.get('childProcesses',[]),execTransitions=result.get('execTransitions',[])))
            return result
        spawn.run=observed_spawn;stream=io.StringIO()
        spawn_cases=['test_child_is_a_separate_process_with_its_own_exit_status','test_missing_executable_leaves_no_child','test_fileport_dup2_inherits_the_open_file_and_rejects_other_ports']
        suite=unittest.TestSuite([spawn.SpawnTests(name) for name in spawn_cases])
        result=unittest.TextTestRunner(stream=stream,verbosity=2).run(suite)
        assert result.wasSuccessful(),stream.getvalue()
        assert control.op('stats')['contexts']==baseline,'Native spawn/exec retained an owned CPU context'
        tlv=load('actual_native_pthread_tlv',STAGE/'tests/arm64-native-tlv-test.py');stream=io.StringIO()
        result=unittest.TextTestRunner(stream=stream,verbosity=2).run(tlv.TLV('test_original_pthread_runtime_keeps_compiled_thread_local_values_independent'))
        assert result.wasSuccessful(),stream.getvalue()
        assert control.op('stats')['contexts']==baseline,'Native pthread/TLV test retained an owned CPU context'
        domain_evidence=None
        if os.environ.get('LUMENWING_TEST_JIT_DOMAINS')=='1':
            from kernel_adapter_test import child
            previous_input=sys.stdin;previous_domain=os.environ.get('LUMENWING_TEST_CODE_DOMAIN');capture=io.StringIO()
            try:
                sys.stdin=io.StringIO('release\n');os.environ['LUMENWING_TEST_CODE_DOMAIN']='1'
                with contextlib.redirect_stdout(capture):child(directory,os.environ['LUMENWING_SHARED_KERNEL_FIXTURE'])
                domain_evidence=json.loads(capture.getvalue());stats=control.op('stats')
                assert stats['contexts']==baseline,stats
                if os.environ.get('LUMENWING_TEST_CACHE_AFFINITY')=='1':assert 3<=stats['jit_instances']<=8,stats
                else:assert stats['jit_instances']==2,stats
            finally:
                sys.stdin=previous_input
                if previous_domain is None:os.environ.pop('LUMENWING_TEST_CODE_DOMAIN',None)
                else:os.environ['LUMENWING_TEST_CODE_DOMAIN']=previous_domain
        return dict(passed=True,actual_native_initializer=True,records=records,full_native_posix_spawn_tests=len(spawn_cases),spawn_records=spawn_records,actual_native_pthread_tlv=True,completed_image_context_retired=True,high_host_descriptor_floor=fillers[-1] if fillers else None,second_domain_native_apple_evidence=domain_evidence,original_device_opened=False,activated_on_original=False,simulator_integrated=False,native_display_verified=False)
    finally:
        if old is None:os.environ.pop('LUMENWING_SHARED_CPU_DIR',None)
        else:os.environ['LUMENWING_SHARED_CPU_DIR']=old
        control.close()
        for descriptor in fillers:os.close(descriptor)
if __name__=='__main__':print(json.dumps(main(sys.argv[1],exercise,profile='simulator-fixture' if os.environ.get('LUMENWING_TEST_JIT_DOMAINS')=='1' else 'native-loader')),flush=True)
