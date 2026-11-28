# mestre Mp3 2.0

Baixador de música em MP3 que roda no terminal do Android, pelo Termux. Fiz pra uso próprio e deixei público porque pode servir pra mais gente.

Não é aplicativo com tela. É menu de texto: você digita o número da opção e ele faz o serviço.

## O que faz

- Busca por nome ou artista e deixa marcar várias faixas de uma vez
- Baixa por link direto, por playlist ou por uma lista em .txt
- Fila com retomada e mais de um download ao mesmo tempo
- Converte pra MP3 no bitrate que você escolher
- Coloca capa e tags nas músicas
- Guarda tudo numa biblioteca com busca e exportação .m3u8
- Monta playlists locais

## Instalação

Precisa de Python e ffmpeg:

pkg update pkg install python ffmpeg git termux-setup-storage

Depois: 

git clone https://github.com/jhonyydev26/mestre-mp3.git cd mestre-mp3 python mestreMp3.py

Na primeira execução ele instala o yt-dlp e o mutagen sozinho. Não precisa instalar na mão.

## Uso

Rode o script e escolha a opção no menu.

1 busca e baixa. Digite o nome ou o artista, ele mostra os resultados e você escolhe quais quer, tipo `1,4,7-9`.

2 é pra quando já tem o link. Cole um por linha e deixe a linha vazia no fim.

3 é pra playlist inteira.

4 lê um arquivo .txt com links ou nomes, um por linha.

5 mostra a fila. Dá pra rodar, remover item, reprocessar o que falhou ou limpar tudo.

6 é a biblioteca, com busca e exportação.

7 são as playlists que você monta.

8 e 9 são histórico e números.

## Configuração

Tudo no menu 10: pasta de saída, bitrate, downloads simultâneos, tentativas por arquivo, template do nome, capa, metadados, normalização de volume, separação por artista e espaço mínimo livre.

A pasta padrão é Downloads/MestreMp3. Se você não rodou o termux-setup-storage, ele usa uma pasta na home.

## Observações

Sem ffmpeg não converte nada, então instale antes.

O 320 kbps é o teto da conversão, não garantia de qualidade. Se a origem for ruim, o arquivo continua ruim.

Download que falha fica marcado como erro e não trava os outros. Reprocesse pelo menu 5.

Banco e configurações ficam em ~/.mestreMp3. Apagar essa pasta zera tudo.

Ctrl+C cancela o que está rodando e deixa o resto na fila.

## Aviso

Uso pessoal. O que você baixar continua sendo dos donos.

## Licença

MIT.


Para salvar direto no arquivo, cole este comando e depois cole o texto, finalizando com uma linha contendo só FIMREAD:
cd ~/mestre-mp3
cat > README.md <<'FIMREAD'

Depois:

git add README.md
git commit -m "readme"
git push
