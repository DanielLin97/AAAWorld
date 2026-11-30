"""Greedy multimodal inference for the base Qwen and the published GRA adapter."""
from PIL import Image


class Reviewer:
    def __init__(self, base, adapter, device):
        import torch
        from transformers import AutoProcessor, Qwen3_5MoeForConditionalGeneration

        self.processor = AutoProcessor.from_pretrained(base)
        self.model = Qwen3_5MoeForConditionalGeneration.from_pretrained(
            base, device_map=device, dtype=torch.bfloat16, attn_implementation="sdpa")
        if adapter:
            from peft import PeftModel
            self.model = PeftModel.from_pretrained(self.model, adapter, is_trainable=False)
        self.model.eval()

    def encode(self, messages):
        processor = self.processor
        text = processor.apply_chat_template(messages, tokenize=False, add_generation_prompt=True,
                                             enable_thinking=False)
        images = []
        for message in messages:
            if isinstance(message["content"], list):
                for block in message["content"]:
                    if block["type"] == "image":
                        with Image.open(block["path"]) as frame:
                            images.append(frame.convert("RGB"))
        options = {"text": text, "return_tensors": "pt", "return_mm_token_type_ids": True,
                   "add_special_tokens": False}
        if images:
            options.update(images=images, images_kwargs={"size": {"shortest_edge": 65536, "longest_edge": 262144}})
        features = processor(**options)
        features = {key: features[key] for key in ("input_ids", "attention_mask", "pixel_values",
                    "image_grid_thw", "mm_token_type_ids") if key in features}
        image_tokens = 0
        if "image_grid_thw" in features:
            image_tokens = int(features["image_grid_thw"].prod(-1).sum().item()) // processor.image_processor.merge_size**2
        return features, {"image_tokens": image_tokens, "prompt_tokens": features["input_ids"].shape[1]}

    def generate(self, features, limit):
        import torch

        features = {key: value.to(self.model.device) for key, value in features.items()}
        tokenizer = self.processor.tokenizer
        with torch.inference_mode():
            output = self.model.generate(**features, do_sample=False, max_new_tokens=limit, use_cache=True,
                                         eos_token_id=tokenizer.convert_tokens_to_ids("<|im_end|>"),
                                         pad_token_id=tokenizer.pad_token_id)
        generated = output[0, features["input_ids"].shape[1]:]
        return tokenizer.decode(generated, skip_special_tokens=True).strip(), len(generated)
