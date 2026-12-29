const API_BASE = "/pluviometro/api/leituras/";
const DISPOSITIVO_PADRAO = "PLUVIO-001";

let graficoChuva = null;
let periodoGraficoAtual = "24h";

document.addEventListener("DOMContentLoaded", function () {
    const botaoCalcular = document.getElementById("btn-calcular-periodo");
    if (botaoCalcular) {
        botaoCalcular.addEventListener("click", calcularVolumePeriodo);
    }

    const selectDispositivo = document.getElementById("select-dispositivo");
    if (selectDispositivo) {
        selectDispositivo.addEventListener("change", function () {
            carregarDashboard();
            carregarGrafico();
        });
    }

    document.querySelectorAll(".btn-periodo-grafico").forEach(function (btn) {
        btn.addEventListener("click", function () {
            document.querySelectorAll(".btn-periodo-grafico").forEach(function (b) {
                b.classList.remove("active");
            });
            btn.classList.add("active");
            periodoGraficoAtual = btn.dataset.periodo || "24h";
            carregarGrafico();
        });
    });

    document.querySelectorAll(".btn-atalho-periodo").forEach(function (btn) {
        btn.addEventListener("click", function () {
            const horas = Number(btn.dataset.horas || 24);
            aplicarAtalhoPeriodo(horas);
        });
    });

    carregarDashboard();
    carregarGrafico();

    setInterval(carregarDashboard, 30000);
    setInterval(carregarGrafico, 30000);
});

// ==================================================
// DASHBOARD
// ==================================================

async function carregarDashboard() {
    const selectDispositivo = document.getElementById("select-dispositivo");
    const dispositivo = selectDispositivo?.value || DISPOSITIVO_PADRAO;
    const url = API_BASE + "resumo/?dispositivo=" + encodeURIComponent(dispositivo);

    try {
        const resposta = await fetch(url);
        if (!resposta.ok) {
            throw new Error("Erro HTTP: " + resposta.status);
        }

        const dados = await resposta.json();

        atualizarElemento("chuva-hoje", formatarMm(dados.chuva_hoje));
        atualizarElemento("chuva-hora", formatarMm(dados.chuva_ultima_hora));
        atualizarElemento("chuva-24h", formatarMm(dados.chuva_24h));
        atualizarElemento("chuva-7d", formatarMm(dados.chuva_7d));
        atualizarElemento("chuva-30d", formatarMm(dados.chuva_30d));
        atualizarElemento("chuva-mes", formatarMm(dados.chuva_mes));
        atualizarElemento("chuva-total", formatarMm(dados.chuva_total));
        atualizarElemento("ultima-leitura", dados.ultima_leitura || "--");
        atualizarElemento("pulsos", dados.pulsos ?? "--");
    } catch (erro) {
        console.error("Erro ao carregar dashboard:", erro);
    }
}

// ==================================================
// GRÁFICO
// ==================================================

async function carregarGrafico() {
    const canvas = document.getElementById("grafico-chuva");
    if (!canvas) {
        return;
    }

    const selectDispositivo = document.getElementById("select-dispositivo");
    const dispositivo = selectDispositivo?.value || DISPOSITIVO_PADRAO;
    const loading = document.getElementById("grafico-loading");
    const erro = document.getElementById("grafico-erro");

    loading?.classList.remove("d-none");
    erro?.classList.add("d-none");

    try {
        const parametros = new URLSearchParams({
            dispositivo: dispositivo,
            periodo: periodoGraficoAtual,
        });
        const url = API_BASE + "grafico/?" + parametros.toString();

        const resposta = await fetch(url);
        if (!resposta.ok) {
            throw new Error("Erro HTTP: " + resposta.status);
        }

        const dados = await resposta.json();
        const somaGrafico = (dados.dados || []).reduce(function (acc, item) {
            return acc + Number(item.chuva_mm || 0);
        }, 0);
        atualizarElemento("total-grafico", "Total: " + formatarMm(somaGrafico));

        criarGrafico(canvas, dados);
    } catch (error) {
        console.error("Erro ao carregar gráfico:", error);
        if (erro) {
            erro.textContent = error.message || "Não foi possível carregar o gráfico.";
            erro.classList.remove("d-none");
        }
    } finally {
        loading?.classList.add("d-none");
    }
}

function criarGrafico(canvas, dados) {
    const labels = (dados.dados || []).map((item) => item.periodo);
    const valores = (dados.dados || []).map((item) => Number(item.chuva_mm));

    if (graficoChuva) {
        graficoChuva.destroy();
        graficoChuva = null;
    }

    const ctx = canvas.getContext("2d");
    const gradiente = ctx.createLinearGradient(0, 0, 0, 320);
    gradiente.addColorStop(0, "rgba(14, 165, 233, 0.9)");
    gradiente.addColorStop(1, "rgba(37, 99, 235, 0.45)");

    graficoChuva = new Chart(canvas, {
        type: "bar",
        data: {
            labels: labels,
            datasets: [
                {
                    label: "Precipitação (mm)",
                    data: valores,
                    backgroundColor: gradiente,
                    borderColor: "#0284c7",
                    borderWidth: 1,
                    borderRadius: 8,
                    maxBarThickness: 36,
                },
            ],
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            interaction: {
                mode: "index",
                intersect: false,
            },
            plugins: {
                legend: {
                    display: false,
                },
                tooltip: {
                    backgroundColor: "#0f172a",
                    padding: 10,
                    cornerRadius: 8,
                    callbacks: {
                        label: function (context) {
                            return " " + Number(context.raw).toFixed(3) + " mm";
                        },
                    },
                },
            },
            scales: {
                x: {
                    grid: {
                        display: false,
                    },
                    ticks: {
                        maxRotation: 0,
                        autoSkip: true,
                        maxTicksLimit: 8,
                    },
                },
                y: {
                    beginAtZero: true,
                    grid: {
                        color: "rgba(148, 163, 184, 0.2)",
                    },
                    border: {
                        display: false,
                    },
                    ticks: {
                        callback: function (value) {
                            return value + " mm";
                        },
                    },
                },
            },
        },
    });
}

// ==================================================
// ATALHOS E CÁLCULO DE VOLUME POR PERÍODO
// ==================================================

function formatarDateTimeLocal(data) {
    const pad = (n) => String(n).padStart(2, "0");
    return (
        data.getFullYear() +
        "-" +
        pad(data.getMonth() + 1) +
        "-" +
        pad(data.getDate()) +
        "T" +
        pad(data.getHours()) +
        ":" +
        pad(data.getMinutes())
    );
}

function aplicarAtalhoPeriodo(horas) {
    const inicioElement = document.getElementById("periodo-inicio");
    const fimElement = document.getElementById("periodo-fim");
    if (!inicioElement || !fimElement) {
        return;
    }

    const agora = new Date();
    const inicio = new Date(agora.getTime() - horas * 60 * 60 * 1000);
    inicioElement.value = formatarDateTimeLocal(inicio);
    fimElement.value = formatarDateTimeLocal(agora);
    calcularVolumePeriodo();
}

async function calcularVolumePeriodo() {
    const dispositivoElement = document.getElementById("select-dispositivo");
    const inicioElement = document.getElementById("periodo-inicio");
    const fimElement = document.getElementById("periodo-fim");
    const botao = document.getElementById("btn-calcular-periodo");
    const resultado = document.getElementById("resultado-periodo");
    const erro = document.getElementById("erro-periodo");
    const volume = document.getElementById("volume-periodo");

    if (
        !dispositivoElement ||
        !inicioElement ||
        !fimElement ||
        !resultado ||
        !erro ||
        !volume
    ) {
        return;
    }

    const dispositivo = dispositivoElement.value || DISPOSITIVO_PADRAO;
    const inicio = inicioElement.value;
    const fim = fimElement.value;

    erro.classList.add("d-none");
    resultado.classList.add("d-none");

    if (!inicio || !fim) {
        mostrarErro(erro, "Informe a data e hora inicial e final.");
        return;
    }

    if (inicio >= fim) {
        mostrarErro(erro, "A data inicial deve ser anterior à data final.");
        return;
    }

    const textoOriginal = botao.innerHTML;
    botao.disabled = true;
    botao.innerHTML =
        '<span class="spinner-border spinner-border-sm me-1" role="status"></span>Calculando...';

    try {
        const parametros = new URLSearchParams({
            dispositivo: dispositivo,
            inicio: inicio,
            fim: fim,
        });

        const resposta = await fetch(API_BASE + "periodo/?" + parametros.toString());
        const dados = await resposta.json();

        if (!resposta.ok) {
            throw new Error(dados.erro || "Erro ao calcular o período.");
        }

        volume.textContent = formatarMm(dados.chuva_mm);
        resultado.classList.remove("d-none");
    } catch (error) {
        console.error("Erro:", error);
        mostrarErro(erro, error.message || "Não foi possível calcular o volume.");
    } finally {
        botao.disabled = false;
        botao.innerHTML = textoOriginal;
    }
}

// ==================================================
// FUNÇÕES AUXILIARES
// ==================================================

function atualizarElemento(id, valor) {
    const elemento = document.getElementById(id);
    if (elemento) {
        elemento.textContent = valor;
    }
}

function formatarMm(valor) {
    if (valor === null || valor === undefined || valor === "") {
        return "--";
    }
    const numero = Number(valor);
    if (isNaN(numero)) {
        return "--";
    }
    return numero.toFixed(3) + " mm";
}

function mostrarErro(elemento, mensagem) {
    elemento.textContent = mensagem;
    elemento.classList.remove("d-none");
}
