"""Select the existing remote Metal provider without starting a server."""
import json
from pathlib import Path
import re


def select_metal_provider(environment, remote_descriptor=None):
    env=dict(environment)
    if remote_descriptor is None:
        return env,{'metal_provider':'inherited'}
    try:
        config=json.loads(env.get('LUMENWING_SIM_METAL','null'))
    except (TypeError,ValueError) as error:
        raise ValueError('Simulator Metal configuration must be a JSON object') from error
    if not isinstance(config,dict) or any(type(config.get(key)) is not str or not config[key]
                                          for key in ('scout','overlay','work')):
        raise ValueError('Remote Metal requires the simulator scout, overlay and work configuration')
    descriptor=Path(remote_descriptor).resolve(strict=True)
    if not descriptor.is_file() or descriptor.stat().st_size>65536:
        raise ValueError('Remote Metal descriptor must be a regular JSON file of at most 64 KiB')
    try:
        endpoint=json.loads(descriptor.read_text())
    except (UnicodeError,ValueError) as error:
        raise ValueError('Remote Metal descriptor is not valid JSON') from error
    if (not isinstance(endpoint,dict) or type(endpoint.get('host')) is not str or not endpoint['host']
            or type(endpoint.get('port')) is not int or not 1<=endpoint['port']<=65535
            or type(endpoint.get('token')) is not str or re.fullmatch('[0-9a-fA-F]{64}',endpoint['token']) is None):
        raise ValueError('Remote Metal descriptor requires a host, valid TCP port and 32-byte authentication token')
    if (endpoint.get('multiple_clients') is not True or type(endpoint.get('max_clients')) is not int
            or not 2<=endpoint['max_clients']<=32):
        raise ValueError('Simulator graphics require a headless endpoint started with --multiple-clients and at least two client slots')
    # The authenticated RemoteLibrary remains responsible for checking the
    # local endpoint and connecting at runtime. No endpoint is contacted here.
    config['remote_descriptor']=str(descriptor)
    env['LUMENWING_SIM_METAL']=json.dumps(config)
    env.pop('VK_DRIVER_FILES',None)
    env.pop('VK_ICD_FILENAMES',None)
    # Describe the route only. A remote server can itself use a software
    # adapter; only its actual device receipt can prove hardware acceleration.
    return env,{'metal_provider':'remote','metal_remote_descriptor':str(descriptor),
                'metal_remote_multiple_clients':True,'metal_remote_max_clients':endpoint['max_clients']}
