# Painel de Fundos

Painel com a rentabilidade diária de fundos, comparada ao CDI. Um robô no GitHub roda sozinho de segunda a sábado: baixa o Informe Diário da CVM e o CDI do Banco Central, refaz as contas e atualiza a página.

Custo: zero (GitHub Actions e GitHub Pages gratuitos em repositório público). Nenhum dado de cliente fica aqui, só dados públicos de fundos.

## Instalação (uma vez, uns 15 minutos, melhor no computador)

1. Crie uma conta em github.com, se ainda não tiver.
2. Clique em **New repository**. Nome: `painel-fundos`. Marque **Public**. Crie.
3. Clique em **uploading an existing file** e arraste o conteúdo desta pasta: `fundos.csv`, `requirements.txt`, `LEIAME.md` e as pastas `scripts` e `docs`. Clique em **Commit changes**.
4. A pasta `.github` costuma ficar oculta no computador, então crie o robô à mão: **Add file > Create new file**, digite o nome `.github/workflows/atualizar.yml`, cole o conteúdo do arquivo `atualizar.yml` que veio no zip e clique em **Commit changes**.
5. Vá em **Actions**, clique em **Atualizar painel** e depois em **Run workflow**. A primeira execução baixa 3 anos de histórico e leva de 5 a 15 minutos. As seguintes levam cerca de 1 minuto.
6. Vá em **Settings > Pages**. Em **Source**, escolha **Deploy from a branch**, branch `main`, pasta `/docs`, e salve. Em alguns minutos o painel fica em `https://SEU-USUARIO.github.io/painel-fundos/`.
7. No iPhone, abra o link no Safari, toque em **Compartilhar > Adicionar à Tela de Início**. Vira um ícone, como um app.

## Trocar fundos

Edite o `fundos.csv` direto no GitHub (ícone de lápis). Uma linha por fundo: `codigo;nome;cnpj;grupo;familia;instituicao` (grupo é `Fundos` ou `Previdência`; família é o título do bloco em que o fundo aparece no painel, por exemplo `Crédito privado`; instituição é a casa do fundo, por exemplo `Itaú` ou `XP`). Família e instituição podem ser o nome que você quiser. Uma instituição nova, como `Bradesco`, ganha sozinha um cartão na tela de entrada e um endereço próprio (`.../painel-fundos/#bradesco`). Na próxima execução, o robô baixa o histórico do fundo novo sozinho. Se o CNPJ estiver errado, o fundo aparece no painel como "Sem dados na CVM".

## Como as contas são feitas

* Retorno = cota final ÷ cota da data-base − 1. A cota da CVM já vem líquida de taxa de administração e de performance, antes do IR.
* Data-base: Dia = cota anterior; Mês = último dia útil do mês anterior; Ano = último dia útil do ano anterior; 12, 24 e 36 meses = mesma data, no passado.
* CDI acumulado no mesmo intervalo, com a série diária do Banco Central (SGS 12). A taxa DI de um dia remunera daquele dia para o seguinte.
* % do CDI = retorno do fundo ÷ CDI acumulado.
* Fundo que não tem cota na data-base (fundo novo) fica sem número naquele período, em vez de mostrar um número enganoso.

## Se algo der errado

* **Robô com X vermelho em Actions:** abra a execução e veja o log. Falha pontual da CVM se resolve sozinha na próxima rodada (são três por dia).
* **Erro de permissão no push:** Settings > Actions > General > Workflow permissions > **Read and write permissions**.
* **Robô parou de rodar:** o GitHub pausa agendamentos de repositórios sem atividade por 60 dias. Como o robô grava dados todo dia, isso não deve acontecer; se acontecer, basta clicar em **Enable workflow** em Actions.
