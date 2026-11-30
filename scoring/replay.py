"""Fixed-budget H0, H1 and H2 replay review, including optional H2 terminal readout."""
from copy import deepcopy
import json
from pathlib import Path

from .protocol import parse_local as parse

BUDGET = {'image_tokens': 4096, 'generated_tokens': 384, 'prompt_tokens': 32768, 'calls': 8}
TOOLS = '''你可以主动查阅本次录像的已保存画面。每次只输出一个JSON：
{"tool":"look","frames":[0,7]} 回看索引画面；
{"tool":"crop","frame":7,"box":[0.1,0.1,0.9,0.9]} 放大归一化矩形；
{"tool":"compare","frames":[2,10]} 比较前后画面；
{"tool":"memory","text":"简短、可核实的证据和待确认事项"} 更新工作记忆。
有足够证据时直接提交原格式评分JSON（overall、tiers、checklist、recommended）。
工具不会提供人工标签；可以随时结束。工具调用和评分共享384个生成token、4096个图像token预算。'''


def tool_frames(value, limit):
    """A single frame index and a list of indices use the same lookup path."""
    if isinstance(value, int) and not isinstance(value, bool):
        value = [value]
    return value[:limit] if isinstance(value, list) else None


class Replay:
    def __init__(self, messages, harness, directory):
        self.harness, self.directory = harness, Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.original = deepcopy(messages)
        self.frames = [b['path'] for m in self.original if isinstance(m['content'],list) for b in m['content'] if b['type']=='image']
        self.description = "\n".join(b["text"] for m in messages if isinstance(m["content"], list)
                                     for b in m["content"] if b["type"] == "text")
        self.history, self.memory, self.calls = [], '', 0
        self.images, self.image_tokens, self.output_tokens, self.prompt_tokens = [], 0, 0, 0
        self.tool_counts = {}
        if harness=='h2':
            self.images = [self.frames[i] for i in sorted({round(k*(len(self.frames)-1)/3) for k in range(4)})]

    def prompt(self, force_score=False):
        if self.harness=='h0':
            return deepcopy(self.original)
        if self.harness=='h1':
            if not self.history:
                return self._prompt(self.frames[:8], '先记录前半段中可见的关键证据和不确定性，最多80字。暂不评分。')
            return self._prompt(self.frames[8:], '结合此前的工作记忆和后半段画面，提交原格式评分JSON。')
        text = ('现在结束取证，直接提交原格式评分JSON。' if force_score else TOOLS)
        text += '\n画面索引（时间顺序）: ' + ', '.join(f'{i}: {Path(p).stem}' for i,p in enumerate(self.frames))
        text += '\n工作记忆: ' + self.memory
        return self._prompt(self.images, text)

    def _prompt(self, images, instruction):
        system = self.original[0]['content']
        return [{'role':'system','content':system},
                {'role':'user','content':self.description}, *deepcopy(self.history),
                {'role':'user','content':[{'type':'image','path':p} for p in images]+[{'type':'text','text':instruction}]}]

    def execute(self, completion):
        self.history.append({'role':'assistant','content':completion})
        if self.harness=='h1':
            self.history.append({'role':'user','content':'继续查阅后半段。'})
            return {'tool':'memory'}
        try:
            action = json.loads(completion[completion.index('{'):completion.rindex('}')+1])
        except (ValueError,TypeError):
            return {'error':'invalid_tool_json'}
        name = action.get('tool') if isinstance(action, dict) else None
        self.images = []
        if name in ('look','compare'):
            indices = tool_frames(action.get('frames', []), 4)
            if indices is None:
                result = {'error':'invalid_tool_arguments','argument':'frames'}
            else:
                self.images = [self.frames[i] for i in indices if isinstance(i,int) and 0<=i<len(self.frames)]
                result = {'tool':name,'frames':indices,'available':len(self.images)}
        elif name=='crop':
            from PIL import Image
            index = action.get('frame',-1)
            box = action.get('box',[])
            if not isinstance(index,int) or not 0<=index<len(self.frames) or not isinstance(box, list) or len(box)!=4 or not all(type(v) in (int, float) for v in box):
                result = {'error':'invalid_crop'}
            else:
                with Image.open(self.frames[index]) as image:
                    coords = [max(0.,min(1.,float(v))) for v in box]
                    left,top,right,bottom = coords
                    pixels = (int(left*image.width), int(top*image.height),
                              int(right*image.width), int(bottom*image.height))
                    if pixels[2] <= pixels[0] or pixels[3] <= pixels[1]:
                        result = {'error': 'empty_crop'}
                    else:
                        path = self.directory / f'crop-{self.calls}.png'
                        image.crop(pixels).save(path)
                        self.images = [str(path)]
                        result = {'tool': name, 'frame': index, 'box': coords}
        elif name=='memory':
            self.memory=str(action.get('text',''))[:1500]
            result={'tool':name,'saved':True}
        else:
            result={'error':'unknown_tool'}
        if result.get('tool'):
            self.tool_counts[name]=self.tool_counts.get(name,0)+1
        self.history.append({'role':'user','content':json.dumps(result,ensure_ascii=False)})
        return result

TERMINAL = ("取证阶段已经结束，现在必须直接提交最终评分。只依据此前已经看到的画面和已有记录，不再调用任何工具，不请求新画面。"
            "只输出一个完整、可解析的原格式评分JSON，包含overall、tiers、checklist、recommended。"
            "沿用原评分标准和checklist项目；不要解释，不要代码块，不要输出tool字段。")


def review(messages, harness, model, directory, terminal=False):
    state = Replay(messages, harness, directory)
    turns = []
    calls = {"h0": 1, "h1": 2, "h2": BUDGET["calls"]}[harness]
    prediction = None
    termination = "call_budget"
    for index in range(calls):
        remaining = BUDGET["generated_tokens"] - state.output_tokens
        if remaining <= 0:
            termination = "generated_token_budget"
            break
        force = index == BUDGET["calls"] - 1 or remaining < 192 or state.image_tokens >= BUDGET["image_tokens"]
        if harness == "h2":
            state.images = state.images[:max(0, (BUDGET["image_tokens"] - state.image_tokens) // 256)]
        prompt = state.prompt(force)
        features, cost = model.encode(prompt)
        if state.image_tokens + cost["image_tokens"] > BUDGET["image_tokens"]:
            termination = "image_token_budget"
            break
        if state.prompt_tokens + cost["prompt_tokens"] > BUDGET["prompt_tokens"]:
            termination = "prompt_token_budget"
            break
        limit = min(remaining, 96) if harness == "h1" and index == 0 else remaining
        completion, tokens = model.generate(features, limit)
        state.calls += 1
        state.output_tokens += tokens
        state.prompt_tokens += cost["prompt_tokens"]
        state.image_tokens += cost["image_tokens"]
        turn = {"prompt": prompt, "completion": completion, "generated_tokens": tokens, **cost}
        turns.append(turn)
        prediction = parse(completion)
        if prediction:
            termination = "submitted_score"
            break
        if index == calls - 1:
            termination = "invalid_score"
            break
        turn["tool_result"] = state.execute(completion)
    supplemental = None
    if harness == "h2" and terminal and turns and prediction is None:
        last = turns[-1]
        prompt = [*last["prompt"], {"role": "assistant", "content": last["completion"]},
                  {"role": "user", "content": TERMINAL}]
        features, cost = model.encode(prompt)
        completion, tokens = model.generate(features, 384)
        prediction = parse(completion)
        supplemental = {"completion": completion, "generated_tokens": tokens, **cost}
    return {"prediction": prediction, "initial_termination": termination,
            "initial_budget": BUDGET, "turns": turns, "supplemental_readout": supplemental}
