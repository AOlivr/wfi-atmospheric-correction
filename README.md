-----------
## **Pré-processamento radiométrico: empilhamento e conversão DN $\rightarrow$ reflectância TOA**

Antes da correção atmosférica (`Py6S`), as imagens brutas distribuídas pelo catálogo do INPE em **Números Digitais (DN)** precisam ser organizadas espectralmente e convertidas para **Reflectância no Topo da Atmosfera (TOA — *Top of Atmosphere*)**. Essa etapa padroniza a ordem das bandas dos sensores WFI (**CBERS-4**, **CBERS-4A** e **AMAZONIA-1**) e corrige automaticamente as variações de irradiância solar e geometria de iluminação na data da aquisição.

-----------

### **1. Empilhamento espectral e limpeza (`STAGE 1` e `STAGE 2`)**

**1.1 Padronização das bandas:** Agrupa os arquivos individuais por cena `(satélite, data, órbita, ponto, nível)` e empilha as 4 bandas espectrais na ordem fixa: **Blue (1), Green (2), Red (3) e NIR (4)** *(mapeando as bandas `13–16` no CBERS-4 e CBERS-4A e `1–4` no AMAZONIA-1)*.

**1.2 Máscara de pixels inválidos:** Identifica pixels com valor `NoData` (`-9999`) ou com valor `0` simultâneo em duas ou mais bandas (bordas da cena), atribuindo `-9999` a todo o vetor espectral e salvando o arquivo intermediário `*_STACK.tif` em `int16` com compressão `LZW`.

**1.3 Limpeza de disco (`run_cleanup`):** Após confirmar a geração íntegra do arquivo `*_STACK.tif`, remove os arquivos `.tif` das bandas individuais para economizar armazenamento, mantendo os metadados `.xml` intactos para a etapa seguinte.

-----------

### **2. Conversão física para reflectância TOA (`STAGE 3`)**

O processamento é executado em blocos espaciais (*windows* de $1024 \times 1024$ pixels) para otimizar o uso de memória RAM e gravar o arquivo final `*_STACK_TOA.tif` (`float32`, compressão `DEFLATE`):

**2.1 Extração do horário de passagem:** Lê a tag `<center>` do metadado `.xml` correspondente para obter o timestamp exato em **UTC** (utilizando `13:55:00 UTC` como *fallback* caso o arquivo não esteja disponível).

**2.2 Calibração radiométrica ($DN \rightarrow L_\lambda$):** Converte os Números Digitais em radiância espectral no sensor utilizando os coeficientes absolutos de calibração ($ACC$) específicos de cada sensor e banda:
   $$L_\lambda = DN \times ACC_\lambda$$
   
**2.3 Geometria solar por pixel ($\cos\theta_s$):** Reprojeta as coordenadas de cada bloco para **WGS84 (`EPSG:4326`)** e calcula o cosseno do ângulo zenital solar ($\theta_s$) pixel a pixel a partir do dia juliano ($DOY$), declinação solar, equação do tempo e longitude local — etapa essencial devido ao amplo campo de visada (*swath* $> 700\text{ km}$) dos sensores WFI.

**2.4 Cálculo da reflectância TOA ($\rho_{TOA}$):** Normaliza a radiância pela irradiância solar exoatmosférica média ($ESUN_\lambda$) e pela distância Terra-Sol em Unidades Astronômicas ($d$):

   $$\rho_{TOA,\lambda} = \frac{\pi \cdot L_\lambda \cdot d^2}{ESUN_\lambda \cdot \cos\theta_s}$$
**2.5 Saída padronizada:** Limita os valores válidos ao intervalo físico $[0.0, 1.5]$, arredonda para 3 casas decimais (`DECIMALS = 3`) e grava o cubo `*_STACK_TOA.tif` pronto para entrar no modelo `6S`.

-----------

## **Processamento radiométrico: conversão reflectância TOA $\rightarrow$ reflectânia de superfície (SR)**

Após o empilhamento das bandas na ordem B(1)G(2)R(3)NIR(4) e a conversão de DN para reflectância TOA, o *script* utiliza, além do arquivo `*.tif` multiespectral, dois dados complementares: **AOT550** (*Aerosol Optical Thickness at 550 nm*) do MERRA-2 e as **Funções de Resposta Espectral** (*Spectral Response Function*) dos sensores WFI dos satélites CBERS-4, CBERS-4A e AMAZONIA-1.

-----------

### **3. Obtenção automatizada de dados diários de AOT550 via MERRA-2 (NASA Earthdata)**

Como os sensores WFI (**CBERS-4**, **CBERS-4A** e **AMAZONIA-1**) não possuem bandas espectrais no infravermelho de ondas curtas (SWIR) para estimar diretamente a carga de aerossóis durante a passagem, utilizamos dados de reanálise atmosférica do modelo **MERRA-2** (*Modern-Era Retrospective analysis for Research and Applications, Version 2*) da NASA para parametrização do modelo de transferência radiativa **6S** (`Py6S`).

Para evitar o *download* manual na plataforma web *NASA Giovanni*, a consulta e o recorte espacial são realizados diretamente via Python na API oficial da NASA (**GES DISC**) por meio da biblioteca `earthaccess`.

-----------

#### **3.1. Configuração de acesso (NASA Earthdata)**

Antes da primeira execução do *script*, é necessário habilitar o acesso aos servidores de dados atmosféricos da NASA:

3.3.1 Crie ou acesse sua conta gratuita no portal [NASA Earthdata Login](https://urs.earthdata.nasa.gov/profile).

3.3.2 No menu superior do perfil, acesse ***Applications*** $\rightarrow$ ***Authorized Apps***.

3.3.3 Clique em ***Approve More Applications***, busque por **`NASA GESDISC DATA ARCHIVE`** e aprove os termos de uso (este passo evita erros de permissão HTTP 401/403 durante o *download*).

3.3.4 Na primeira execução do script (`earthaccess.login(persist=True)`), informe seu usuário e senha no terminal; as credenciais ficarão salvas localmente (`_netrc`) para as execuções seguintes.

-----------

### **4. Fluxo de extração e sincronização com a cena em reflectância TOA (`Py6S`)**

O *script* automatiza a leitura dos metadados da imagem e o recorte dos dados atmosféricos em quatro etapas:

**4.1 Identificação do horário exato da passagem (`UTC`):** Lê a tag `<center>` do arquivo `.xml` correspondente à cena (ou utiliza o horário padrão `13:55:00 UTC` como *fallback*).

**4.2 Definição da extensão espacial (*Bounding Box*):** Lê os limites geográficos do arquivo GeoTIFF (`_STACK.tif`) e os reprojeta para coordenadas geográficas em graus decimais (**WGS84 / `EPSG:4326`**).

**4.3 Consulta e recorte via *streaming* (`M2T1NXAER v5.12.4`):** Acessa o produto horário do MERRA-2 (resolução espacial de $0.5^\circ \times 0.625^\circ$), seleciona a variável **`TOTEXTTAU`** (*Total Aerosol Extinction AOT 550 nm*) no passo temporal mais próximo ao horário de aquisição da imagem e recorta apenas o *bounding box* da cena.

**4.4 Saída para o modelo 6S:** Calcula o valor médio de **AOT550** da cena para parametrizar o `Py6S` e exporta a grade recortada em formato NetCDF (`.nc`) para eventual inspeção espacial.

from wfi_pipeline import stacking, cleaning, toa_reflectance, sr_reflectance

# O usuário define apenas a pasta onde estão as bandas individuais + arquivos .xml
PASTA_TRABALHO = r"C:\Users\User\Downloads\Py6s"

# 1. Empilha as bandas individuais (Blue, Green, Red, NIR) -> gera *_STACK.tif
stacking(PASTA_TRABALHO)

# 2. Remove as bandas individuais originais (mantendo XMLs e *_STACK.tif)
cleaning(PASTA_TRABALHO)

# 3. Converte o *_STACK.tif (DN) para reflectância TOA -> gera *_STACK_TOA.tif
toa_reflectance(PASTA_TRABALHO)

# 4. Consulta o AOT550 no MERRA-2 e converte *_STACK_TOA.tif para reflectância de superfície (6S)
#    Salva os resultados em PASTA_TRABALHO / "Output_SR"
sr_reflectance(
    pasta_trabalho=PASTA_TRABALHO,
    earthdata_user="seu_usuario_earthdata",
    earthdata_pass="sua_senha_earthdata",
)