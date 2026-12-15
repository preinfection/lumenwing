"""Renderer selection is explicit, offline and preserves the original setup."""
import importlib.util
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools/simulator'))
from metal_options import select_metal_provider


class MetalOptions(unittest.TestCase):
    def setUp(self):
        self.temporary=tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.descriptor=Path(self.temporary.name)/'endpoint.json'
        self.token='ab'*32
        self.endpoint={'host':'127.0.0.1','port':12345,'token':self.token,'multiple_clients':True,'max_clients':8}
        self.descriptor.write_text(json.dumps(self.endpoint))
        self.config={'scout':'/assets/scout','overlay':'/assets/overlay','work':'/owned/work','backend':'/assets/local.so'}
        self.env={'LUMENWING_SIM_METAL':json.dumps(self.config),'VK_DRIVER_FILES':'/drivers/lvp.json',
                  'VK_ICD_FILENAMES':'/drivers/old.json','UNRELATED':'keep'}

    def test_default_preserves_the_existing_environment_without_inspecting_endpoint(self):
        original=dict(self.env)
        env,receipt=select_metal_provider(self.env)
        self.assertEqual(env,original);self.assertIsNot(env,self.env)
        self.assertEqual(receipt,{'metal_provider':'inherited'})

    def test_remote_route_removes_linux_software_override_without_changing_caller(self):
        original=dict(self.env)
        env,receipt=select_metal_provider(self.env,self.descriptor)
        selected=json.loads(env['LUMENWING_SIM_METAL'])
        self.assertEqual(selected,{**self.config,'remote_descriptor':str(self.descriptor.resolve())})
        self.assertNotIn('VK_DRIVER_FILES',env);self.assertNotIn('VK_ICD_FILENAMES',env)
        self.assertEqual(env['UNRELATED'],'keep');self.assertEqual(self.env,original)
        self.assertEqual(receipt['metal_provider'],'remote');self.assertNotIn(self.token,json.dumps(receipt))

    def test_preflight_does_not_connect_or_claim_hardware(self):
        with patch.object(socket,'create_connection',side_effect=AssertionError('no server may be contacted')):
            _,receipt=select_metal_provider(self.env,self.descriptor)
        self.assertNotIn('adapter',receipt);self.assertNotIn('hardware',receipt)

    def test_missing_assets_are_rejected(self):
        for value in (None,'null','[]','{}',json.dumps({'scout':'x','work':'x'})):
            with self.subTest(value=value),self.assertRaisesRegex(ValueError,'requires'):
                select_metal_provider({} if value is None else {'LUMENWING_SIM_METAL':value},self.descriptor)

    def test_invalid_configuration_does_not_disclose_contents(self):
        with self.assertRaises(ValueError) as result:
            select_metal_provider({'LUMENWING_SIM_METAL':'invalid '+self.token},self.descriptor)
        self.assertNotIn(self.token,str(result.exception))

    def test_missing_endpoint_is_rejected(self):
        self.descriptor.unlink()
        with self.assertRaises(FileNotFoundError):select_metal_provider(self.env,self.descriptor)

    def test_single_client_endpoint_cannot_stall_other_simulator_graphics_workers(self):
        for fields in ({'multiple_clients':False},{'multiple_clients':None},{'max_clients':1},
                       {'max_clients':True},{'max_clients':33}):
            self.descriptor.write_text(json.dumps({**self.endpoint,**fields}))
            with self.subTest(fields=fields),self.assertRaisesRegex(ValueError,'headless endpoint'):
                select_metal_provider(self.env,self.descriptor)

    def test_invalid_endpoint_fields_are_rejected_without_disclosing_token(self):
        for fields in ({'host':''},{'port':True},{'port':0},{'port':65536},{'token':'cd'*31},
                       {'token':'zz'*32},{'token':None}):
            self.descriptor.write_text(json.dumps({**self.endpoint,**fields}))
            with self.subTest(fields=fields),self.assertRaises(ValueError) as result:
                select_metal_provider(self.env,self.descriptor)
            self.assertNotIn(self.token,str(result.exception))

    def test_oversized_and_non_json_descriptors_are_rejected(self):
        for contents in ('x'*65537,'not json','null','[]'):
            self.descriptor.write_text(contents)
            with self.subTest(length=len(contents)),self.assertRaises(ValueError):
                select_metal_provider(self.env,self.descriptor)

    def test_bad_cli_configuration_cannot_create_or_launch_a_run(self):
        spec=importlib.util.spec_from_file_location('simulator_cli',ROOT/'tools/simulator/run.py')
        cli=importlib.util.module_from_spec(spec);spec.loader.exec_module(cli)
        argv=['run.py','--metal-remote-descriptor',str(self.descriptor)]
        with patch.object(sys,'argv',argv),patch.dict(os.environ,{},clear=True),\
             patch.object(cli.subprocess,'Popen',side_effect=AssertionError('no process may start')),\
             patch.object(cli.tempfile,'mkdtemp',side_effect=AssertionError('no run may be created')),\
             patch('sys.stderr'),self.assertRaises(SystemExit) as result:
            cli.main()
        self.assertEqual(result.exception.code,2)


if __name__=='__main__':unittest.main()
