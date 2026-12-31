# GxGet 1.3.3

© 2026 Gx. Todos os direitos reservados.

Widget flutuante para Windows com as suas **fotos e GIFs em slideshow**, o
**Spotify** como função principal de música (além de um player interno para
músicas e links), **Pinterest**, **TikTok** e o **videoclipe** opcional da
música no lugar das fotos.

O GxGet tem ícone próprio (a **caixa de CD com estrelas vermelhas**),
configuração, atalho e pasta de fotos próprios — e **começa sempre sem fotos**.

## ✨ Funcionalidades

- 🎞 **Slideshow** de fotos/GIFs com pasta vigiada em tempo real
- 🎵 **Player de música**: Spotify (SMTC), YouTube, SoundCloud, player local
- 📌 **Pinterest**: busca, ranking por votos, download qualidade original
- 🎬 **TikTok**: link direto ou busca, download até 1080p
- 📺 **Videoclipe**: busca no YouTube, cache 1GB, ajuste livre (pan/zoom)
- 📐 **Formatos do widget**: Retrato, Quadrado, Paisagem (16:9) e Cinema (21:9)
- ⏩ **Velocidade**: GIFs e vídeos em 0,5x, 1x, 1,5x, 2x ou 3x (menu)
- 🔊 **Boost >100%**: Equalizer APO integrado
- 🔄 **Auto-updater**: GitHub Releases, instalação silenciosa
- ⌨️ **Atalhos**: Ctrl+F (buscar), Ctrl+O (fotos), Ctrl+P (Pinterest), Ctrl+T (TikTok)

## 🚀 Instalação

### Usuario final
1. Baixe `GxGet-Setup.exe` da [Release mais recente](https://github.com/akaogx/GxGet/releases)
2. Execute o instalador
3. Pronto! Atalhos criados na Área de Trabalho e Menu Iniciar

### Desenvolvedor
```powershell
# Clone
git clone https://github.com/akaogx/GxGet.git
cd GxGet

# Setup ambiente
python -m venv .venv
.venv\Scripts\activate
pip install -e ".[dev]"

# Rode direto do fonte
python -m gxget
```

## 🏗 Arquitetura

```
src/gxget/
├── core/           # Domínio puro (modelos, erros) — sem I/O
├── config/         # Settings tipados (Pydantic + .env)
├── services/       # Adapters I/O (YouTube, Pinterest, TikTok, Spotify)
├── ui/             # Widget PySide6
└── main.py         # Entry point
```

**Princípios:**
- Core sem dependências externas (testável 100% com mocks)
- Services implementam `Protocol` → fácil mock em testes
- Config centralizada, tipada, com `.env`
- Injeção de dependência via `ServiceFactory`

## 🧪 Qualidade

```powershell
# Lint + format
ruff check src tests
ruff format src tests

# Typecheck
mypy src

# Testes
pytest -v

# Tudo junto (CI local)
ruff check src tests && ruff format --check src tests && mypy src && pytest -v
```

## 📦 Build do Instalador

```powershell
# Requer NSIS instalado
powershell -ExecutionPolicy Bypass -File installer/build.ps1

# Opções
-SkipRuntime   # Reaproveita Python/wheels já baixados
-NoCompile     # Só monta payload, não compila .exe
```

Gera `dist/GxGet-Setup.exe` (~86 MB) com:
- Python 3.12 embedded + todas dependências
- FFmpeg/QtMultimedia para vídeo
- Equalizer APO + script de instalação

## 🔧 Configuração (.env)

```ini
GXGET_LOG_LEVEL=INFO
GXGET_LOCAL_PLAYER=true
GXGET_VIDEO_CLIP_ENABLED=false
GXGET_UPDATER_REPO=akaogx/GxGet
GXGET_UPDATER_CHECK_INTERVAL_HOURS=6
```

## 🔄 Auto-Updater

1. Crie Release no GitHub com tag `v1.3.4` + anexe `GxGet-Setup.exe`
2. App checa na inicialização + a cada 6h
3. Baixa novo `.exe` → instala silencioso (`/S`) → reinicia

## 📋 Atalhos

| Tecla | Ação |
|-------|------|
| Ctrl+F | Buscar música |
| Ctrl+O | Adicionar fotos |
| Ctrl+P | Pesquisar Pinterest |
| Ctrl+T | TikTok (link/busca) |
| Ctrl+M | Minimizar para bandeja |
| Ctrl + Roda | Zoom |
| Espaço | Play/Pause |

## 📄 Licença

© 2026 Gx. Todos os direitos reservados.

Uso de bibliotecas terceiras:
- Python, PySide6/Qt, pycaw, comtypes, psutil, yt-dlp
- Equalizer APO (boost >100%)
- Mídia do Pinterest, TikTok, YouTube, SoundCloud → cache local, uso pessoal