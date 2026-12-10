"""The actual Python conversation process uses native commands and model IPC."""
import json
import sys
from pathlib import Path
from capability.tests.native_support import NativeKernel, PROJECT


def test_with_model_sends_the_prompts_and_returns_the_answer(tmp_path):
    provider = tmp_path / 'provider.py'
    recorded = tmp_path / 'seen.json'
    provider.write_text('''import json,sys
from pathlib import Path
request=json.loads(sys.stdin.readline())
if request['operation']=='resolve':
    value={'capability':request['capability'],'card_id':'test','provider':'fixture','model':'fixture','context_limit':256000,'call_params':{},'api_key_env':'','env_file':''}
else:
    Path(sys.argv[1]).write_text(json.dumps(request['body'],ensure_ascii=False),encoding='utf-8')
    value='项目分析在这里'
print(json.dumps({'event':'result','result':value},ensure_ascii=False),flush=True)
''', encoding='utf-8')
    with NativeKernel(tmp_path, {'LINOPE_MODEL_DRIVER': json.dumps([sys.executable, str(provider), str(recorded)])}) as kernel:
        kernel.call('model use model.fixture')
        pid = kernel.call('process start context_scheduler')['processes'][0]['pid']
        prompt = PROJECT / 'capability/prompt/prompt_card/context_scheduler'
        kernel.call(f'load tool {pid} forever -- {prompt / "identity.md"}')
        kernel.call(f'load tool {pid} forever -- {prompt / "system_02_tools.md"}')
        result = kernel.call(f'load tool {pid} with model -- 请你详细分析桌面上的Linope项目')
        assert result == '项目分析在这里'
        text = recorded.read_text(encoding='utf-8')
        assert 'You are the linope agent' in text
        assert 'tools.read' in text or 'Use the read tool' in text
        assert '请你详细分析桌面上的Linope项目' in text
        assert not any(event['kind'] == 'command.failed' for event in kernel.events)
