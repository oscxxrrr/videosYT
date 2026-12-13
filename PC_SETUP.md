# Vídeos 100 % animados con tu PC (gratis)

Tu PC (RX 6600 XT) genera cada escena como un clip de vídeo con **Wan 2.2 TI2V 5B + LoRA Turbo**
en ComfyUI-Zluda. GitHub Actions queda de respaldo: si a las 18:00 tu PC no ha publicado, publica
Actions con imágenes + efectos (y los 2 clips gratis de Hugging Face).

## 1. Instalar ComfyUI-Zluda (una vez)
Ya está descargado en `C:\ComfyUI-Zluda` y los modelos en `C:\ComfyUI-Zluda\models\...`:

| Carpeta | Archivo |
|---|---|
| diffusion_models | Wan2_2-TI2V-5B_fp8_e4m3fn_scaled_KJ.safetensors (5,3 GB) |
| loras | Wan22_TI2V_5B_Turbo_lora_rank_64_fp16.safetensors (0,3 GB) |
| text_encoders | umt5_xxl_fp8_e4m3fn_scaled.safetensors (6,7 GB) |
| vae | wan2.2_vae.safetensors (1,4 GB) |
| vae_approx | lighttaew2_2.safetensors (45 MB, decodificador rápido) |
| diffusion_models | z-image-turbo-fp8-e4m3fn.safetensors (6,2 GB, imágenes) |
| text_encoders | qwen_3_4b_fp8_mixed.safetensors (5,6 GB) |
| vae | ae.safetensors (0,3 GB) |

1. Abre `C:\ComfyUI-Zluda` y haz doble clic en **install-n.bat** (tarda 15-30 min; necesita el
   AMD HIP SDK 6.2, que ya tienes). Al terminar se abre ComfyUI en el navegador: ya funciona.
2. La primera generación compila cosas de la GPU y es MUY lenta (puede tardar 20-40 min). Las
   siguientes van mucho más rápido.

## 2. Probar un clip
Con ComfyUI abierto, desde WSL:
```bash
cd ~/proyectos/videosYT && source .venv/bin/activate
python -m src.animate output/2026-12-12_parte1/scene_03.png "a young hero smiles and looks at the sky"
```
Dice cuántos segundos tardó. Con 12 escenas el vídeo tarda unas 12 veces eso.
Si va muy lento, baja `frames` (p. ej. 49) en `config.yaml → animation.comfyui`; si va sobrado, sube
`width/height` a 576x1024 para más calidad.

## 3. Automatizar
En PowerShell (clic derecho en `scripts\windows\instalar_tarea.ps1` → Ejecutar con PowerShell):
crea la tarea diaria de las 15:00. Genera el vídeo (~1 h 50 min: 12 imágenes con Z-Image ≈ 40 min y
12 clips con Wan ≈ 58 min; acaba hacia las 16:50), libera la gráfica y **lo sube a las 17:30**.
Si a las 15:00 el PC está apagado, se ejecuta en cuanto lo enciendas
(hasta las 17:00; a partir de 17:15 las escenas que falten van sin animar para llegar a las 17:30).
Si ese día no se enciende, publica GitHub Actions a las 18:00.
Registro de cada día: `output/pc_logs/AAAA-MM-DD.log`.
