---
license: apache-2.0
library_name: peft
base_model: Qwen/Qwen3.5-35B-A3B
base_model_relation: adapter
tags:
  - lora
  - game-evaluation
  - vision-language
---

# AAAWorld GRA · Qwen3.5-35B-A3B

This LoRA adapter is the AAAWorld Game Review Agent trained with supervised fine-tuning (step 13000). Use it with the original Qwen3.5-35B-A3B vision-language model to review generated games using their prompts and play evidence.

```python
from peft import PeftModel
from transformers import AutoProcessor, Qwen3_5MoeForConditionalGeneration

base = "Qwen/Qwen3.5-35B-A3B"
processor = AutoProcessor.from_pretrained(base)
model = Qwen3_5MoeForConditionalGeneration.from_pretrained(
    base, dtype="auto", device_map="auto"
)
model = PeftModel.from_pretrained(model, "Lance1573/AAAWorld-GRA-35B-A3B").eval()
```

The evaluation runner prepares evidence, prompts the reviewer and exports its judgments. Use the same evidence and protocol when comparing reviewers. [AAAWorld scoring code](https://github.com/InfRec-Cardinal/AAAWorld/tree/main/scoring)
