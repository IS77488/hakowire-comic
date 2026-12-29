# ComfyUI Workflow Templates

These API-format workflow JSON templates are loaded automatically by `visual_adapter.py` when `HAKOWIRE_VISUAL_LOCAL_KIND=comfyui`:

- `anima-v1.1-gguf.json`: **Anima Aesthetic v1.1 (GGUF)** text-to-image template (`qwen_image_vae.safetensors`).
- `qwen-image-2.1-turbo-gguf.json`: **Qwen-Image-2.1-Turbo (GGUF)** text-to-image and multi-reference editing template (`qwen_image_2.1_vae_bf16.safetensors`).

Do **not** mix the two VAEs across models. Dimensions should be multiples of 32 (`1024x1024`, `1280x704`, `768x1344`).
Configure `HAKOWIRE_VISUAL_LOCAL_URL` to point at your running local ComfyUI server (e.g. `http://127.0.0.1:8188`).
