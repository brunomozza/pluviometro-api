import gc
import os
import socket
import time

import network
import ubinascii
import urequests
from machine import WDT, Pin, disable_irq, enable_irq

# ==========================================
# CONFIGURAÇÃO DO WI-FI E API
# ==========================================

try:
    # Opcional: crie pico_secrets.py no Pico com REDES_WIFI e API_KEY
    from pico_secrets import API_KEY, REDES_WIFI
except ImportError:
    REDES_WIFI = [
        {
            "ssid": "MOZZA",
            "senha": "mozzaALVES@301"
        },
        {
            "ssid": "NewLife_Mozzaquatro",
            "senha": "5599005321"
        },
        {
            "ssid": "iPhone",
            "senha": "12345678"
        }
    ]
    API_KEY = "V-KjyVUw9A9LDcWOp1i47Q6PvSnhIJCNCv0XcnJ1auE"


wifi = network.WLAN(network.STA_IF)
wifi.active(True)


# ==========================================
# CONFIGURAÇÕES DA API
# ==========================================

API_LEITURAS = (
    "https://brunomozza.com.br"
    "/pluviometro/api/leituras/"
)

API_RESUMO = (
    "https://brunomozza.com.br"
    "/pluviometro/api/leituras/resumo/"
)

DISPOSITIVO = "PLUVIO-001"

MM_POR_PULSO = 0.2794

HTTP_TIMEOUT_S = 10

# Backoff entre tentativas de envio quando a API falha
RETRY_INICIAL_MS = 5000
RETRY_MAX_MS = 60000

# Watchdog (opcional; no RP2350 o máximo é ~8388 ms)
USAR_WDT = False
wdt = WDT(timeout=8000) if USAR_WDT else None


def alimentar_wdt():
    if wdt is not None:
        wdt.feed()


# ==========================================
# SENSOR
# ==========================================

sensor = Pin(
    15,
    Pin.IN,
    Pin.PULL_UP
)


# ==========================================
# LED
# ==========================================

led = Pin(
    "LED",
    Pin.OUT
)

led.off()


# ==========================================
# CONTROLE DO LED
# ==========================================

led_pulso_ativo = False
ultimo_pulso_led = 0
TEMPO_LED_PULSO = 500

led_wifi_estado = False
ultimo_led_wifi = time.ticks_ms()
INTERVALO_LED_WIFI = 500


def piscar_led(quantidade, intervalo_ms=150):
    """Pisca o LED para indicar conexão Wi-Fi."""
    for _ in range(quantidade):
        led.on()
        time.sleep_ms(intervalo_ms)
        led.off()
        time.sleep_ms(intervalo_ms)
        alimentar_wdt()


def sinal_wifi_conectado():
    """Indica conexão Wi-Fi bem-sucedida através de 5 piscadas."""
    print("LED: Wi-Fi conectado")
    led.off()
    piscar_led(5, 150)
    led.off()


def atualizar_led():
    """
    Controla o LED durante a operação normal.
    Prioridade: 1. Pulso do pluviômetro, 2. Wi-Fi desconectado, 3. Conectado.
    """
    global led_pulso_ativo
    global ultimo_pulso_led
    global led_wifi_estado
    global ultimo_led_wifi

    agora = time.ticks_ms()

    if led_pulso_ativo:
        if time.ticks_diff(agora, ultimo_pulso_led) < TEMPO_LED_PULSO:
            led.on()
            return
        else:
            led_pulso_ativo = False
            led.off()

    if not wifi.isconnected():
        if time.ticks_diff(agora, ultimo_led_wifi) >= INTERVALO_LED_WIFI:
            ultimo_led_wifi = agora
            led_wifi_estado = not led_wifi_estado
            if led_wifi_estado:
                led.on()
            else:
                led.off()
        return

    led_wifi_estado = False
    led.off()


# ==========================================
# CONTADOR E BUFFER
# ==========================================

pulsos = 0
pulsos_buffer = 0
pulsos_desde_salvamento = 0
pulsos_buffer_salvo = 0
ultimo_salvamento_buffer = time.ticks_ms()

# Flag para logar pulso no loop principal (fora da ISR)
novo_pulso_para_log = False

BUFFER_FILE = "buffer_pulsos.txt"

INTERVALO_SALVAR_BUFFER_MS = 60000
PULSOS_PARA_SALVAR_BUFFER = 10

ultimo_pulso = 0
DEBOUNCE_MS = 300

# Controle de idempotência e backoff de envio
chave_pendente = None
pulsos_chave_pendente = 0
proximo_envio_ms = 0
backoff_atual_ms = RETRY_INICIAL_MS

# Cache do resumo para a página local
CACHE_RESUMO_MS = 15000
resumo_cache = {}
ultimo_resumo_ms = 0


# ==========================================
# BUFFER PERSISTENTE DE PULSOS
# ==========================================

def carregar_buffer():
    """Recupera da Flash os pulsos ainda não confirmados pela API."""
    try:
        with open(BUFFER_FILE, "r") as arquivo:
            valor = arquivo.read().strip()

        if valor == "":
            return 0

        valor = int(valor)
        if valor < 0:
            return 0

        print()
        print("================================")
        print("Buffer recuperado da Flash")
        print("Pulsos pendentes:", valor)
        print("Chuva pendente:", round(valor * MM_POR_PULSO, 3), "mm")
        print("================================")
        return valor
    except Exception:
        print("Nenhum buffer anterior encontrado.")
        return 0


def salvar_buffer(valor):
    """Persiste o contador de pulsos pendentes (chamar apenas no loop principal)."""
    global pulsos_buffer_salvo
    global pulsos_desde_salvamento
    global ultimo_salvamento_buffer

    try:
        valor = int(valor)
        if valor < 0:
            valor = 0

        arquivo_temp = BUFFER_FILE + ".tmp"
        with open(arquivo_temp, "w") as arquivo:
            arquivo.write(str(valor))

        try:
            os.rename(arquivo_temp, BUFFER_FILE)
        except Exception:
            try:
                with open(BUFFER_FILE, "w") as arquivo:
                    arquivo.write(str(valor))
            except Exception as e:
                print("Erro ao gravar buffer:", e)
                return False

        pulsos_buffer_salvo = valor
        pulsos_desde_salvamento = 0
        ultimo_salvamento_buffer = time.ticks_ms()
        print("Buffer salvo na Flash:", valor, "pulso(s)")
        return True
    except Exception as e:
        print("Erro ao salvar buffer:", e)
        return False


def verificar_salvamento_buffer():
    """Salva periodicamente o buffer na Flash."""
    agora = time.ticks_ms()

    irq_state = disable_irq()
    buffer_atual = pulsos_buffer
    desde_salvamento = pulsos_desde_salvamento
    enable_irq(irq_state)

    precisa_salvar_por_quantidade = desde_salvamento >= PULSOS_PARA_SALVAR_BUFFER
    precisa_salvar_por_tempo = (
        time.ticks_diff(agora, ultimo_salvamento_buffer) >= INTERVALO_SALVAR_BUFFER_MS
    )

    if buffer_atual != pulsos_buffer_salvo:
        if precisa_salvar_por_quantidade or precisa_salvar_por_tempo:
            salvar_buffer(buffer_atual)


pulsos_buffer = carregar_buffer()
pulsos_buffer_salvo = pulsos_buffer


# ==========================================
# CONECTAR AO WI-FI
# ==========================================

rede_atual = None
ip = "0.0.0.0"


def conectar_wifi():
    global rede_atual
    global ip

    print()
    print("================================")
    print("Procurando redes Wi-Fi...")
    print("================================")

    try:
        redes_disponiveis = wifi.scan()
    except Exception as e:
        print("Erro ao procurar redes Wi-Fi:", e)
        return False

    ssids_disponiveis = []
    for rede in redes_disponiveis:
        try:
            ssid = rede[0].decode("utf-8")
        except Exception:
            try:
                ssid = str(rede[0])
            except Exception:
                continue
        if ssid not in ssids_disponiveis:
            ssids_disponiveis.append(ssid)

    print()
    print("Redes encontradas:")
    if not ssids_disponiveis:
        print("Nenhuma rede encontrada.")
    else:
        for ssid in ssids_disponiveis:
            print(" -", ssid)

    for rede in REDES_WIFI:
        ssid = rede["ssid"]
        senha = rede["senha"]

        if ssid not in ssids_disponiveis:
            print("\nRede não encontrada:", ssid)
            continue

        print("\nTentando conectar:", ssid)
        try:
            wifi.disconnect()
        except Exception:
            pass

        time.sleep_ms(500)
        alimentar_wdt()

        try:
            wifi.connect(ssid, senha)
        except Exception as e:
            print("Erro ao iniciar conexão:", e)
            continue

        inicio = time.ticks_ms()
        while not wifi.isconnected():
            alimentar_wdt()
            if time.ticks_diff(time.ticks_ms(), inicio) > 10000:
                break
            print(".", end="")
            time.sleep(1)

        if wifi.isconnected():
            try:
                ip = wifi.ifconfig()[0]
            except Exception:
                ip = "0.0.0.0"
            rede_atual = ssid

            print()
            print("\n================================")
            print("✓ Wi-Fi conectado!")
            print("Rede:", ssid)
            print("IP do Pico:", ip)
            print("================================")
            sinal_wifi_conectado()
            return True

        print("\n✗ Não foi possível conectar em:", ssid)

    rede_atual = None
    ip = "0.0.0.0"
    print("\n================================")
    print("✗ Nenhuma rede Wi-Fi disponível.")
    print("================================")
    return False


conectar_wifi()


# ==========================================
# INTERRUPÇÃO DO SENSOR (ENXUTA)
# ==========================================

def detectar_pulso(pin):
    """ISR enxuta: apenas debounce, contadores e flags sem alocar memória."""
    global pulsos
    global pulsos_buffer
    global pulsos_desde_salvamento
    global ultimo_pulso
    global led_pulso_ativo
    global ultimo_pulso_led
    global novo_pulso_para_log

    agora = time.ticks_ms()
    if time.ticks_diff(agora, ultimo_pulso) > DEBOUNCE_MS:
        pulsos += 1
        pulsos_buffer += 1
        pulsos_desde_salvamento += 1
        ultimo_pulso = agora
        led_pulso_ativo = True
        ultimo_pulso_led = agora
        novo_pulso_para_log = True


sensor.irq(
    trigger=Pin.IRQ_FALLING,
    handler=detectar_pulso
)


def logar_pulso_se_houver():
    """Imprime informações do pulso no loop principal (seguro fora da ISR)."""
    global novo_pulso_para_log

    if not novo_pulso_para_log:
        return

    irq_state = disable_irq()
    novo_pulso_para_log = False
    total_local = pulsos
    buffer_atual = pulsos_buffer
    enable_irq(irq_state)

    print()
    print("================================")
    print("Pulso detectado!")
    print("Pulsos locais:", total_local)
    print("Pulsos no buffer:", buffer_atual)
    print("Chuva acumulada desde o boot:", round(total_local * MM_POR_PULSO, 3), "mm")
    print("Chuva pendente para API:", round(buffer_atual * MM_POR_PULSO, 3), "mm")
    print("================================")


# ==========================================
# HELPERS HTTP COM TIMEOUT E GC
# ==========================================

def _gerar_idempotency_key():
    try:
        sufixo = ubinascii.hexlify(os.urandom(4)).decode()
    except Exception:
        sufixo = str(time.ticks_ms())
    return "{}-{}-{}".format(DISPOSITIVO, time.ticks_ms(), sufixo)


def _http_post(url, json_dados, headers):
    try:
        return urequests.post(url, json=json_dados, headers=headers, timeout=HTTP_TIMEOUT_S)
    except TypeError:
        return urequests.post(url, json=json_dados, headers=headers)


def _http_get(url):
    try:
        return urequests.get(url, timeout=HTTP_TIMEOUT_S)
    except TypeError:
        return urequests.get(url)


# ==========================================
# ENVIAR LEITURA PARA API
# ==========================================

def enviar_leitura():
    global pulsos_buffer
    global chave_pendente
    global pulsos_chave_pendente
    global proximo_envio_ms
    global backoff_atual_ms

    agora = time.ticks_ms()
    if proximo_envio_ms and time.ticks_diff(agora, proximo_envio_ms) < 0:
        return False

    irq_state = disable_irq()
    buffer_atual = pulsos_buffer
    enable_irq(irq_state)

    if buffer_atual <= 0:
        return False

    if not wifi.isconnected():
        return False

    # Reutiliza a mesma idempotency_key e quantidade em caso de retry
    if chave_pendente is None or pulsos_chave_pendente <= 0 or pulsos_chave_pendente > buffer_atual:
        pulsos_chave_pendente = buffer_atual
        chave_pendente = _gerar_idempotency_key()

    pulsos_a_enviar = pulsos_chave_pendente
    chuva_mm = round(pulsos_a_enviar * MM_POR_PULSO, 3)

    dados = {
        "dispositivo": DISPOSITIVO,
        "pulsos": pulsos_a_enviar,
        "chuva_mm": chuva_mm,
        "idempotency_key": chave_pendente,
    }
    headers = {
        "X-API-Key": API_KEY,
    }

    print()
    print("================================")
    print("Enviando buffer para API...")
    print("Pulsos:", pulsos_a_enviar)
    print("Chuva:", chuva_mm, "mm")
    print("Chave:", chave_pendente)
    print("================================")

    resposta = None
    try:
        gc.collect()
        resposta = _http_post(API_LEITURAS, dados, headers)
        print("HTTP POST:", resposta.status_code)

        if 200 <= resposta.status_code < 300:
            print("✓ Buffer registrado na API!")

            irq_state = disable_irq()
            pulsos_buffer -= pulsos_a_enviar
            if pulsos_buffer < 0:
                pulsos_buffer = 0
            buffer_restante = pulsos_buffer
            enable_irq(irq_state)

            chave_pendente = None
            pulsos_chave_pendente = 0
            proximo_envio_ms = 0
            backoff_atual_ms = RETRY_INICIAL_MS

            salvar_buffer(buffer_restante)
            print("Pulsos ainda pendentes:", buffer_restante)
            return True

        try:
            texto_erro = resposta.text
        except Exception:
            texto_erro = "Sem detalhes"

        print("Erro API:", texto_erro)
        print("Buffer mantido:", buffer_atual)

    except Exception as e:
        print("\nErro no POST:", e)
        print("Buffer mantido:", buffer_atual)

    finally:
        if resposta is not None:
            try:
                resposta.close()
            except Exception:
                pass
        gc.collect()

    # Aplica backoff exponencial em caso de falha
    proximo_envio_ms = time.ticks_add(time.ticks_ms(), backoff_atual_ms)
    print("Próxima tentativa em", backoff_atual_ms // 1000, "s")
    backoff_atual_ms = min(backoff_atual_ms * 2, RETRY_MAX_MS)
    return False


# ==========================================
# CONSULTAR RESUMO DA API (COM CACHE)
# ==========================================

def obter_resumo():
    global resumo_cache
    global ultimo_resumo_ms

    if not wifi.isconnected():
        return resumo_cache

    agora = time.ticks_ms()
    if resumo_cache and time.ticks_diff(agora, ultimo_resumo_ms) < CACHE_RESUMO_MS:
        return resumo_cache

    url = API_RESUMO + "?dispositivo=" + DISPOSITIVO
    resposta = None

    try:
        gc.collect()
        print("\nConsultando resumo...")
        resposta = _http_get(url)
        print("HTTP GET:", resposta.status_code)

        if resposta.status_code == 200:
            resumo_cache = resposta.json()
            ultimo_resumo_ms = time.ticks_ms()
            return resumo_cache

        print("Erro GET:", resposta.status_code)
        return resumo_cache
    except Exception as e:
        print("Erro ao consultar resumo:", e)
        return resumo_cache
    finally:
        if resposta is not None:
            try:
                resposta.close()
            except Exception:
                pass
        gc.collect()


# ==========================================
# CRIAR PÁGINA HTML
# ==========================================

def criar_pagina():
    chuva_hoje = 0
    chuva_ultima_hora = 0
    chuva_mes = 0
    chuva_total = 0
    total_pulsos = 0
    ultima_leitura = "Sem leitura"

    dados = obter_resumo()
    if dados:
        chuva_hoje = dados.get("chuva_hoje", 0)
        chuva_ultima_hora = dados.get("chuva_ultima_hora", 0)
        chuva_mes = dados.get("chuva_mes", 0)
        chuva_total = dados.get("chuva_total", 0)
        total_pulsos = dados.get("pulsos", 0)
        ultima_leitura = dados.get("ultima_leitura", "Sem leitura")

    irq_state = disable_irq()
    pulsos_pendentes = pulsos_buffer
    enable_irq(irq_state)
    chuva_pendente = pulsos_pendentes * MM_POR_PULSO

    if wifi.isconnected():
        status_wifi = "🟢 Wi-Fi conectado"
        nome_rede = rede_atual
        endereco_ip = ip
    else:
        status_wifi = "🔴 Wi-Fi desconectado"
        nome_rede = "Nenhuma"
        endereco_ip = "0.0.0.0"

    html = """<!DOCTYPE html>
<html>
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<meta http-equiv="refresh" content="30">
<title>Pluviômetro</title>
<style>
body { font-family: Arial, sans-serif; background: #f2f2f2; margin: 0; padding: 20px; text-align: center; }
h1 { margin-bottom: 5px; }
.subtitulo { color: #666; margin-bottom: 20px; }
.grid { max-width: 800px; margin: auto; display: grid; grid-template-columns: repeat(2, 1fr); gap: 15px; }
.card { background: white; padding: 25px; border-radius: 15px; box-shadow: 0 3px 10px rgba(0,0,0,0.15); }
.label { color: #666; font-size: 17px; margin-bottom: 10px; }
.valor { font-size: 38px; font-weight: bold; }
.unidade { font-size: 18px; color: #666; }
.dispositivo { margin-top: 20px; background: white; padding: 15px; border-radius: 12px; }
.status { margin-top: 15px; font-weight: bold; }
@media (max-width: 600px) { .grid { grid-template-columns: 1fr; } }
</style>
</head>
<body>
<h1>🌧️ Pluviômetro</h1>
<div class="subtitulo">Monitoramento de chuva</div>
<div class="grid">
<div class="card"><div class="label">Chuva hoje</div><div class="valor">""" + str(round(float(chuva_hoje), 2)) + """</div><div class="unidade">mm</div></div>
<div class="card"><div class="label">Última hora</div><div class="valor">""" + str(round(float(chuva_ultima_hora), 2)) + """</div><div class="unidade">mm</div></div>
<div class="card"><div class="label">Chuva no mês</div><div class="valor">""" + str(round(float(chuva_mes), 2)) + """</div><div class="unidade">mm</div></div>
<div class="card"><div class="label">Chuva total</div><div class="valor">""" + str(round(float(chuva_total), 2)) + """</div><div class="unidade">mm</div></div>
<div class="card"><div class="label">Pulsos registrados</div><div class="valor">""" + str(total_pulsos) + """</div></div>
<div class="card"><div class="label">Pulsos pendentes</div><div class="valor">""" + str(pulsos_pendentes) + """</div><div class="unidade">""" + str(round(float(chuva_pendente), 3)) + """ mm</div></div>
</div>
<div class="dispositivo">
Dispositivo: <strong>""" + DISPOSITIVO + """</strong><br><br>
Última leitura:<br>""" + str(ultima_leitura) + """<br><br>
Rede Wi-Fi: <strong>""" + str(nome_rede) + """</strong><br>
IP: <strong>""" + str(endereco_ip) + """</strong>
</div>
<div class="status">""" + status_wifi + """</div>
</body>
</html>
"""
    return html


# ==========================================
# SERVIDOR WEB
# ==========================================

addr = socket.getaddrinfo("0.0.0.0", 80)[0][-1]
server = socket.socket()
server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
server.bind(addr)
server.listen(1)
server.settimeout(0.1)

print("\n================================")
print("Servidor Web iniciado!")
print("Acesse:", "http://" + ip if wifi.isconnected() else "Wi-Fi ainda não conectado")
print("================================")


# ==========================================
# CONTROLE DE RECONEXÃO E LOOP PRINCIPAL
# ==========================================

ultima_verificacao_wifi = time.ticks_ms()
INTERVALO_VERIFICACAO_WIFI = 10000

while True:
    alimentar_wdt()
    atualizar_led()
    logar_pulso_se_houver()
    verificar_salvamento_buffer()

    agora = time.ticks_ms()
    if time.ticks_diff(agora, ultima_verificacao_wifi) >= INTERVALO_VERIFICACAO_WIFI:
        ultima_verificacao_wifi = agora
        if not wifi.isconnected():
            print("\n================================")
            print("⚠ Wi-Fi desconectado!")
            print("Tentando reconectar...")
            print("================================")
            conectar_wifi()

    if wifi.isconnected() and pulsos_buffer > 0:
        enviar_leitura()

    client = None
    try:
        client, endereco = server.accept()
        print("\nCliente:", endereco)
        client.recv(1024)
        print("Requisição recebida")

        html = criar_pagina()
        html_bytes = html.encode("utf-8")

        response = (
            "HTTP/1.1 200 OK\r\n"
            "Content-Type: text/html; charset=utf-8\r\n"
            "Content-Length: " + str(len(html_bytes)) + "\r\n"
            "Connection: close\r\n\r\n"
        )
        client.send(response.encode("utf-8"))

        tamanho = 512
        for inicio in range(0, len(html_bytes), tamanho):
            client.send(html_bytes[inicio:inicio + tamanho])

        print("✓ Página enviada!")
    except Exception as e:
        if str(e) != "[Errno 110] ETIMEDOUT":
            print("\nErro servidor web:", e)
    finally:
        if client is not None:
            try:
                client.close()
            except Exception:
                pass

    time.sleep_ms(50)
