import asyncio
import random
from telethon import TelegramClient
from telethon.errors import FloodWaitError, TimedOutError
from telethon.tl.functions.channels import (
    CreateChannelRequest,
    EditAdminRequest,
    EditPhotoRequest,
    InviteToChannelRequest,
    LeaveChannelRequest,
)
from telethon.tl.functions.messages import EditChatDefaultBannedRightsRequest
from telethon.tl.types import ChatAdminRights, ChatBannedRights, InputPeerUser
import os
import time
from dotenv import load_dotenv

# Load environment variables (bots ficam em bots.env como lista linha-a-linha, não via dotenv)
load_dotenv('config.env')

BOTS_ENV_FILE = os.getenv('BOTS_ENV', 'bots.env')
BOTS_FIXED_COUNT = int(os.getenv('BOTS_FIXED_COUNT', '5'))
BOTS_VARIABLE_COUNT = int(os.getenv('BOTS_VARIABLE_COUNT', '15'))


def _env_bool(key, default=True):
    """Lê true/false do env (1/0, true/false, sim/não, ativado/desativado, etc.). Valor desconhecido usa default."""
    val = os.getenv(key)
    if val is None or not str(val).strip():
        return default
    s = str(val).strip().lower()
    if s in ('0', 'false', 'no', 'off', 'nao', 'não', 'desativado', 'desligado'):
        return False
    if s in ('1', 'true', 'yes', 'on', 'sim', 'ativado', 'ligado'):
        return True
    return default


BOTS_VARIABLE_RANDOM = _env_bool('BOTS_VARIABLE_RANDOM', default=True)


def _parse_bots_env_line(raw):
    """Uma linha = um username de bot; linhas vazias e # comentários ignorados.
    Aceita ainda formato antigo BOT_USERNAME_N=valor para compatibilidade."""
    line = raw.strip()
    if not line or line.startswith('#'):
        return None
    if '=' in line:
        key, _, val = line.partition('=')
        if 'BOT_USERNAME' not in key.upper():
            return None
        line = val.strip()
    if not line:
        return None
    if line.startswith('@'):
        line = line[1:].strip()
    return line or None


def load_bots_lines_from_file(path):
    if not os.path.isfile(path):
        print(f"Aviso: ficheiro de bots não encontrado: {path}")
        return []
    lines = []
    with open(path, 'r', encoding='utf-8') as f:
        for raw in f:
            u = _parse_bots_env_line(raw)
            if u:
                lines.append(u)
    return lines


def build_bots_slots(all_lines, n_fixed, n_variable, randomize_variables=True):
    """Primeiros n_fixed = fixos; do restante (pool) escolhem-se até n_variable bots.
    Com randomize_variables=True, a escolha é aleatória sem repetição (random.sample)."""
    if len(all_lines) < n_fixed:
        raise ValueError(
            f"«{BOTS_ENV_FILE}» precisa de pelo menos {n_fixed} linhas (bots fixos); "
            f"encontradas {len(all_lines)}."
        )
    fixed = all_lines[:n_fixed]
    pool_full = all_lines[n_fixed:]
    if not pool_full:
        variable = []
    elif randomize_variables:
        k = min(n_variable, len(pool_full))
        variable = random.sample(pool_full, k)
    else:
        variable = pool_full[:n_variable]
    return fixed + variable


_BOTS_LINES = load_bots_lines_from_file(BOTS_ENV_FILE)
try:
    BOTS = build_bots_slots(
        _BOTS_LINES,
        BOTS_FIXED_COUNT,
        BOTS_VARIABLE_COUNT,
        BOTS_VARIABLE_RANDOM,
    )
except ValueError as err:
    print(err)
    BOTS = []
# 1.º bot fixo recebe o posto «Proprietário» na lista de admins
NEW_OWNER = BOTS[0] if BOTS else None

# Configuration
API_ID = os.getenv('API_ID')
API_HASH = os.getenv('API_HASH')
PHONE_NUMBER = os.getenv('PHONE_NUMBER')
GROUP_PHOTO = os.getenv('GROUP_PHOTO')
GROUP_DESCRIPTION = os.getenv('GROUP_DESCRIPTION')
# Conta de automação sai do grupo após /add (true) ou permanece membro (false)
LEAVE_GROUP = _env_bool('LEAVE_GROUP', default=True)

# Loop diário
RUN_DAILY = _env_bool('RUN_DAILY', default=True)
RUN_DAILY_SLEEP_HOURS = float(os.getenv('RUN_DAILY_SLEEP_HOURS', '24'))

# Resiliência a rede / interrupções
NETWORK_RETRY_MAX = int(os.getenv('NETWORK_RETRY_MAX', '10'))
NETWORK_RETRY_BASE_SEC = float(os.getenv('NETWORK_RETRY_BASE_SEC', '4'))
NETWORK_RETRY_CAP_SEC = float(os.getenv('NETWORK_RETRY_CAP_SEC', '120'))
START_RETRY_MAX = int(os.getenv('START_RETRY_MAX', '15'))

_RETRYABLE_NET = (
    ConnectionError,
    TimeoutError,
    OSError,
    BrokenPipeError,
    ConnectionResetError,
    ConnectionAbortedError,
    asyncio.TimeoutError,
    TimedOutError,
)

def pause_with_message(message, seconds=3):
    print(message)
    print(f"Aguardando {seconds} segundos...")
    time.sleep(seconds)

async def ensure_client_connected(client):
    if client.is_connected():
        return
    print("Ligação ao Telegram perdida — a reconectar...")
    await client.connect()

async def with_network_retry(client, descricao, coro_factory, max_tentativas=None):
    """
    Executa coro_factory() (deve devolver uma coroutine) com reconexão e backoff.
    Trata quedas de internet, timeouts e FloodWait do Telegram.
    """
    limite = max_tentativas if max_tentativas is not None else NETWORK_RETRY_MAX
    atraso = NETWORK_RETRY_BASE_SEC
    falhas_rede = 0
    while True:
        await ensure_client_connected(client)
        try:
            return await coro_factory()
        except FloodWaitError as e:
            seg = min(int(getattr(e, 'seconds', 0) or 0) + 2, 3600)
            print(f"Telegram pediu espera de {seg}s («{descricao}»).")
            await asyncio.sleep(seg)
        except _RETRYABLE_NET as e:
            falhas_rede += 1
            if falhas_rede >= limite:
                print(f"Esgotadas as tentativas de rede para «{descricao}»: {e}")
                raise
            print(
                f"Falha de rede em «{descricao}» ({falhas_rede}/{limite}): {e}. "
                f"Nova tentativa em ~{int(atraso)}s..."
            )
            await asyncio.sleep(atraso + random.uniform(0, min(3.0, atraso)))
            atraso = min(atraso * 2, NETWORK_RETRY_CAP_SEC)

async def start_client_with_retry(client):
    falhas = 0
    atraso = NETWORK_RETRY_BASE_SEC
    while falhas < START_RETRY_MAX:
        await ensure_client_connected(client)
        try:
            await client.start(phone=PHONE_NUMBER)
            return
        except FloodWaitError as e:
            seg = min(int(getattr(e, 'seconds', 0) or 0) + 2, 3600)
            print(f"Telegram pediu espera de {seg}s (início de sessão).")
            await asyncio.sleep(seg)
        except _RETRYABLE_NET as e:
            falhas += 1
            print(
                f"Falha de rede ao iniciar sessão ({falhas}/{START_RETRY_MAX}): {e}. "
                f"Nova tentativa em ~{int(atraso)}s..."
            )
            await asyncio.sleep(atraso + random.uniform(0, min(3.0, atraso)))
            atraso = min(atraso * 2, NETWORK_RETRY_CAP_SEC)
    raise RuntimeError(
        f"Não foi possível iniciar sessão após {START_RETRY_MAX} falhas de rede."
    )

async def add_as_admin(client, channel, user, rank="Administrador"):
    try:
        # Add as admin with full permissions
        pause_with_message(f"Adicionando {user} como administrador com todas as permissões...")
        await with_network_retry(
            client,
            f"promover admin {user}",
            lambda: client(EditAdminRequest(
                channel=channel,
                user_id=user,
                admin_rights=ChatAdminRights(
                    change_info=True,
                    post_messages=True,
                    edit_messages=True,
                    delete_messages=True,
                    ban_users=True,
                    invite_users=True,
                    pin_messages=True,
                    add_admins=True,
                    manage_call=True
                ),
                rank=rank
            )),
        )
        
        # Wait to ensure admin rights are properly set
        pause_with_message(f"{user} adicionado como administrador com sucesso!", 10)
        
        return True
    except Exception as e:
        print(f"Erro ao adicionar {user} como administrador: {str(e)}")
        return False

async def automation_account_leaves_group(client, channel, group_name):
    """Faz a conta da automação sair do grupo (sem apagar o grupo)."""
    pause_with_message("Saindo do grupo (a conta de automação deixa de ser membro)...")
    try:
        await with_network_retry(
            client,
            "sair do grupo",
            lambda: client(LeaveChannelRequest(channel)),
        )
        pause_with_message(f"Conta saiu de «{group_name}». O grupo permanece ativo.", 3)
    except Exception as e:
        print(f"Erro ao sair do grupo: {e}")

async def main():
    print("Iniciando automação do Telegram...")
    print(f"Sair do grupo após configurar (LEAVE_GROUP): {'ativado' if LEAVE_GROUP else 'desativado'}")
    if BOTS:
        n_var = max(0, len(BOTS) - BOTS_FIXED_COUNT)
        modo = "aleatória" if BOTS_VARIABLE_RANDOM else "primeiras linhas do pool"
        print(
            f"Bots em «{BOTS_ENV_FILE}»: {BOTS_FIXED_COUNT} fixos + {n_var} variáveis "
            f"(até {BOTS_VARIABLE_COUNT}, escolha {modo}) = {len(BOTS)} no total"
        )
    else:
        print(f"Aviso: nenhum bot carregado — verifique «{BOTS_ENV_FILE}».")
    
    client = TelegramClient(
        'session_name',
        API_ID,
        API_HASH,
        connection_retries=15,
        request_retries=10,
        retry_delay=2,
        timeout=30,
        auto_reconnect=True,
    )
    try:
        await start_client_with_retry(client)

        # Read group names from file
        with open('groups.txt', 'r', encoding='utf-8') as f:
            group_names = [line.strip() for line in f if line.strip()]

        for index, group_name in enumerate(group_names, 1):
            try:
                print(f"\n=== Processando grupo {index}/{len(group_names)}: {group_name} ===")
                pause_with_message(f"Criando grupo: {group_name}")

                # Create group
                result = await with_network_retry(
                    client,
                    f"criar grupo «{group_name}»",
                    lambda: client(CreateChannelRequest(
                        title=group_name,
                        about=GROUP_DESCRIPTION,
                        megagroup=True
                    )),
                )
                channel = result.chats[0]

                pause_with_message("Grupo criado com sucesso!", 5)

                # Set group photo
                if os.path.exists(GROUP_PHOTO):
                    pause_with_message("Configurando foto do grupo...")
                    foto = await with_network_retry(
                        client,
                        "enviar foto do grupo",
                        lambda: client.upload_file(GROUP_PHOTO),
                    )
                    await with_network_retry(
                        client,
                        "definir foto do grupo",
                        lambda: client(EditPhotoRequest(channel=channel, photo=foto)),
                    )
                    pause_with_message("Foto configurada com sucesso!", 5)

                # Remove all permissions from regular users
                pause_with_message("Removendo permissões dos usuários...")
                await with_network_retry(
                    client,
                    "permissões padrão do grupo",
                    lambda: client(EditChatDefaultBannedRightsRequest(
                        channel,
                        ChatBannedRights(
                            until_date=None,
                            send_messages=True,
                            send_media=True,
                            send_stickers=True,
                            send_gifs=True,
                            send_games=True,
                            send_inline=True,
                            embed_links=True,
                            send_polls=True,
                            change_info=True,
                            invite_users=True,
                            pin_messages=True
                        )
                    )),
                )
                pause_with_message("Permissões removidas com sucesso!", 5)

                # Add bots as admins (BOT_USERNAME_1 = proprietário; demais = Bot)
                pause_with_message("Adicionando bots como administradores...")
                for bot in BOTS:
                    if not bot:
                        continue
                    rank = "Proprietário" if bot == NEW_OWNER else "Bot"
                    if await add_as_admin(client, channel, bot, rank=rank):
                        pause_with_message(f"Bot {bot} adicionado como administrador com sucesso!", 3 if rank == "Bot" else 15)
                    else:
                        print(f"Falha ao adicionar bot {bot} como administrador. Continuando...")

                # Enviar a mensagem /add no chat do grupo
                pause_with_message("Enviando mensagem /add no chat do grupo...")
                await with_network_retry(
                    client,
                    "enviar /add",
                    lambda: client.send_message(channel, '/add'),
                )
                pause_with_message("Mensagem /add enviada com sucesso!", 5)

                if LEAVE_GROUP:
                    await automation_account_leaves_group(client, channel, group_name)
                else:
                    print("LEAVE_GROUP=desativado — a conta permanece no grupo.")

                pause_with_message(f"Grupo {group_name} configurado com sucesso!", 50)
                print(f"\n{'='*50}")

            except Exception as e:
                print(f"Erro ao processar grupo {group_name}: {str(e)}")
                pause_with_message("Continuando com o próximo grupo...", 5)
                try:
                    await ensure_client_connected(client)
                except Exception as recon_err:
                    print(f"Aviso: não foi possível garantir ligação após o erro: {recon_err}")
                continue

        print("\nAutomação concluída!")
    finally:
        try:
            if client.is_connected():
                await client.disconnect()
        except Exception as e:
            print(f"Aviso ao desligar cliente: {e}")


async def run_daily_loop():
    while True:
        await main()
        if not RUN_DAILY:
            return
        segundos = max(0, int(RUN_DAILY_SLEEP_HOURS * 3600))
        print(f"\nCiclo concluído. Pausando por {RUN_DAILY_SLEEP_HOURS}h...")
        await asyncio.sleep(segundos)

if __name__ == '__main__':
    print("""
=== Automação de Grupos Telegram ===
    
Antes de começar:
1. Preencha o arquivo config.env com suas informações
2. Preencha bots.env: 5 fixos + pool; por omissão 15 bots escolhidos ao acaso do pool (BOTS_VARIABLE_RANDOM)
3. Adicione os nomes dos grupos em groups.txt
4. Coloque a foto do grupo no caminho especificado em config.env
    
Pressione Enter para começar...""")
    input()

    asyncio.run(run_daily_loop())
