# PromoFinder

**Plataforma multiplataforma (Web e Android) de busca e monitoramento de promoções de hardware, componentes eletrônicos e periféricos.**

Pesquise peças de computador e periféricos em tempo real com preços do Google Shopping Brasil via **SerpApi**, acompanhe ofertas ranqueadas por desconto e sincronize favoritos e alertas de preço entre o navegador e o aplicativo Android.

---

## Stack

| Camada | Tecnologia |
| :--- | :--- |
| **Backend** | Python 3.12 · FastAPI · SQLAlchemy (Async) · Pydantic v2 |
| **Banco de dados** | SQLite (`aiosqlite`) automático local (compatível com PostgreSQL) |
| **Busca de Produtos** | SerpApi (`google_shopping` — Brasil, filtrado para hardware e periféricos) |
| **Frontend Web** | React 18 · TypeScript · Vite · Tailwind CSS |
| **Mobile** | Android Nativo · Java · XML · Retrofit · Gson |
| **Containers** | Docker & Docker Compose (opcional) |

---

## Pré-requisitos

Antes de iniciar, tenha instalado na máquina:

1. **Python 3.11 ou superior** (recomendado: Python 3.12)
2. **Node.js 18 ou superior** (com `npm`)
3. **Android Studio** *(opcional — necessário apenas para executar o aplicativo mobile)*
4. **Docker Desktop** *(opcional — caso prefira subir via containers)*
5. Uma chave gratuita da **SerpApi**:
   * Crie uma conta gratuita em [serpapi.com](https://serpapi.com/users/sign_up).
   * Copie a sua **Private API Key** no painel inicial.

---

## 1. Configurar variáveis de ambiente (`.env`)

Na pasta raiz do projeto (`promofinder/`), crie ou edite o arquivo `.env` com base no `.env.example`:

```env
APP_ENV=development
APP_DEBUG=true

# Chave secreta JWT (gere uma string aleatória segura)
SECRET_KEY=promofinder-secret-key-2026

# Chave da SerpApi (obrigatória para buscar ofertas reais)
SERPAPI_API_KEY=cole_sua_chave_serpapi_aqui
SERPAPI_COUNTRY=br
SERPAPI_LANGUAGE=pt
SERPAPI_LOCATION=Brazil
SERPAPI_CACHE_TTL_SECONDS=3600

# Origens liberadas no CORS para o frontend Web
BACKEND_CORS_ORIGINS=["http://localhost:5173","[http://127.0.0.1:5173](http://127.0.0.1:5173)"]
```

### Variáveis principais

| Variável | Descrição |
| :--- | :--- |
| `SECRET_KEY` | Chave secreta usada na assinatura dos tokens JWT |
| `SERPAPI_API_KEY` | Private API Key da conta SerpApi para consultas no Google Shopping Brasil |
| `SERPAPI_CACHE_TTL_SECONDS` | Tempo de cache em memória das buscas (padrão: `3600` segundos) para economizar créditos |

> **Escopo das buscas e banco local:** As consultas são filtradas automaticamente pelo módulo `product_relevance.py` para retornar apenas **hardware, componentes eletrônicos e periféricos** (placas de vídeo, processadores, memórias RAM, SSDs, fontes, gabinetes, monitores, mouses, teclados, headsets etc.), descartando itens fora de categoria. Não é necessário instalar PostgreSQL ou Redis para rodar localmente: o backend cria o arquivo `backend/promofinder.db` e todas as tabelas automaticamente na inicialização.

---

## 2. Desenvolvimento local (sem Docker)

### Backend (FastAPI)

Abra um terminal na pasta `promofinder/backend` e execute:

**Windows (PowerShell):**
```powershell
py -3.12 -m venv venv
Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope Process
.\venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
pip install aiosqlite
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

*(Caso precise recriar um ambiente virtual antigo antes, rode `deactivate` e `Remove-Item -Recurse -Force venv`).*

**Linux / macOS:**
```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
pip install aiosqlite
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

### Frontend Web (React + Vite)

Em um **segundo terminal**, acesse `promofinder/frontend` e inicie o servidor de desenvolvimento:

```bash
npm install
npm run dev
```

| Serviço | URL |
| :--- | :--- |
| **Frontend Web** | http://localhost:5173 |
| **Backend API** | http://localhost:8000 |
| **Swagger UI (Docs)** | http://localhost:8000/docs |
| **ReDoc** | http://localhost:8000/redoc |

O Vite já está configurado para fazer proxy de `/api` para `http://localhost:8000`. O idioma da interface (português, inglês e espanhol) e o tema claro/escuro podem ser alternados no cabeçalho.

---

## 3. Subir com Docker Compose (opcional)

Com o **Docker Desktop** em execução, pare eventuais processos locais nas portas `8000` e `5173` e execute na raiz `promofinder/`:

```bash
docker compose up --build -d
```

* O banco SQLite fica persistido localmente em `./backend/data/promofinder.db`.
* O Nginx do container frontend faz proxy automático de `/api/` para o container `backend:8000`.
* Para acompanhar os logs: `docker compose logs -f`
* Para encerrar os containers: `docker compose down`

---

## 4. Integração com o aplicativo Android (`promofinder-cell`)

O aplicativo Android em Java consome diretamente a API REST do backend (`GET /api/v1/products/search/live`, `GET /api/v1/deals`, `/api/v1/auth/...` e `/api/v1/users/...`), compartilhando os mesmos usuários, favoritos e alertas de preço da versão Web.

1. Certifique-se de que o backend está rodando com `--host 0.0.0.0` na porta `8000`.
2. Abra o projeto Android no **Android Studio** e escolha o modo de conexão:
   * **Emulador do Android Studio:** utiliza `http://10.0.2.2:8000/` (padrão do emulador para alcançar o `localhost` do PC).
   * **Celular físico conectado via cabo USB (ADB):** rode no terminal do Android Studio para redirecionar a porta `8000` do aparelho para o computador (usando `http://localhost:8000/` no app):
     ```powershell
     & "$env:LOCALAPPDATA\Android\Sdk\platform-tools\adb.exe" reverse tcp:8000 tcp:8000
     ```
   * **Celular físico via Wi-Fi (mesma rede do PC):** configure o IPv4 local do computador (ex.: `http://192.168.0.10:8000/`).

---

## Executar testes

```bash
cd backend
python -m pytest
python -m pytest -v
python -m pytest app/tests/test_deal_analyzer.py
```

---

## Endpoints principais

### Autenticação

| Método | Endpoint | Descrição |
| :--- | :--- | :--- |
| `POST` | `/api/v1/auth/register` | Cadastrar novo usuário |
| `POST` | `/api/v1/auth/login` | Login (`form-data` com e-mail e senha) |
| `POST` | `/api/v1/auth/refresh` | Renovar `access_token` |
| `POST` | `/api/v1/auth/logout` | Revogar `refresh_token` |

### Produtos e Ofertas

| Método | Endpoint | Descrição |
| :--- | :--- | :--- |
| `GET` | `/api/v1/products/search` | Buscar produtos com paginação |
| `GET` | `/api/v1/products/search/live` | Busca ao vivo filtrada via SerpApi (Google Shopping) |
| `GET` | `/api/v1/products/{id}` | Detalhe do produto |
| `GET` | `/api/v1/products/{id}/offers` | Ofertas do produto |
| `POST` | `/api/v1/products/{id}/favorite` | Adicionar aos favoritos |
| `DELETE` | `/api/v1/products/{id}/favorite` | Remover dos favoritos |
| `GET` | `/api/v1/deals` | Listar melhores ofertas ranqueadas (`pc` ou `peripherals`) |

### Usuário

| Método | Endpoint | Descrição |
| :--- | :--- | :--- |
| `GET` | `/api/v1/users/me` | Dados do perfil autenticado |
| `GET` | `/api/v1/users/me/alerts` | Listar alertas de preço |
| `POST` | `/api/v1/users/me/alerts` | Criar alerta de preço |
| `DELETE` | `/api/v1/users/me/alerts/{id}` | Excluir alerta de preço |
| `GET` | `/api/v1/users/me/notifications` | Listar notificações |

---

## Arquitetura

```
┌───────────────────────────────┐     ┌───────────────────────────────┐
│  React Frontend (Web SPA)     │     │  Android App (Java / Retrofit)│
│  React · TypeScript · Vite    │     │  XML · Gson · OkHttp          │
└───────────────┬───────────────┘     └───────────────┬───────────────┘
                │                                     │
                └──────────────────┬──────────────────┘
                                   │ REST JSON (/api/v1/)
┌──────────────────────────────────▼──────────────────────────────────┐
│  FastAPI Backend (Python 3.12)                                      │
│  auth · products · deals · users · admin                            │
│  JWT Auth (bcrypt) · SQLAlchemy Async · Pydantic v2                 │
└───────────────┬──────────────────────────────────┬──────────────────┘
                │                                  │
┌───────────────▼───────────────┐  ┌───────────────▼──────────────────┐
│  SQLite (aiosqlite)           │  │  SerpApi (Google Shopping BR)    │
│  users · favorites · alerts   │  │  Filtro hardware & periféricos   │
└───────────────────────────────┘  └──────────────────────────────────┘
```

---

## Estrutura de pastas

```
.
├── backend/
│   ├── app/
│   │   ├── api/v1/            # Rotas REST (auth, products, deals, users, admin)
│   │   ├── core/              # Configurações (.env), banco async e segurança JWT
│   │   ├── integrations/      # SerpApiShoppingService (Google Shopping BR)
│   │   ├── models/            # Modelos ORM SQLAlchemy
│   │   ├── repositories/      # Acesso a dados
│   │   ├── schemas/           # Schemas Pydantic
│   │   ├── services/          # Filtro de relevância e análise de ofertas
│   │   └── tests/             # Testes automatizados (pytest)
│   ├── alembic/               # Migrations
│   ├── Dockerfile
│   └── requirements.txt
├── frontend/
│   ├── src/
│   │   ├── components/        # Navbar, ProductCard, controles de tema/idioma
│   │   ├── hooks/             # useAuth, useApi
│   │   ├── i18n/              # Traduções (PT, EN, ES)
│   │   ├── pages/             # Telas da aplicação
│   │   ├── services/          # Cliente Axios e serviços da API
│   │   ├── types/             # Tipagens TypeScript
│   │   └── utils/             # Formatação de moeda e classificação
│   ├── Dockerfile
│   └── nginx.conf
├── .env
└── docker-compose.yml
```

---

## Licença

MIT