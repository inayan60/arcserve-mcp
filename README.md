# Arcserve MCP — laboratório offline

Núcleo reutilizável para transformar respostas de backup em contratos pequenos e validados para clientes MCP. Esta distribuição é **um laboratório offline**, não uma integração pronta para conectar a servidores ou executar recuperação.

## Problema e arquitetura

Saídas de catálogo e APIs de backup têm campos sensíveis, paginação parcial e estados ambíguos. O núcleo preserva avisos, valida identidade e limites, projeta somente campos permitidos e distingue metadados de prova de recuperação.

```text
Cliente MCP → SDK oficial MCP 2 → IntegrationService
                                → módulos UDP / Backup / catálogo / contratos
                                → transporte injetado ou DemoTransport sintético
```

O pacote `arcserve_mcp` conserva os adaptadores e contratos existentes. Os contratos de restore estão presentes para estudo e testes, mas o demo recusa essas operações. Workers privilegiados, deploy, contas, chaves e configurações operacionais não são distribuídos. `SshWorkerTransport` não possui execução de subprocessos por padrão: sem runner injetado, falha com `not_configured`. Os testes usam runners simulados; nenhum SSH é iniciado.

## Executar

Requer Python com suporte às dependências fixadas em `requirements.txt`; validado nesta entrega com Python 3.14.9 no Windows x64, MCP 2.3.0 e uvicorn 0.54.0.

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m unittest discover -s tests -v
.venv\Scripts\python.exe -m arcserve_mcp.server --stdio
```

Em Linux/macOS, substitua o executável do ambiente por `.venv/bin/python`; essas plataformas não foram executadas nesta entrega. Stdio usa autenticação do processo local e não abre uma porta.

Para HTTP exclusivamente em `127.0.0.1:8002`, gere uma capacidade efêmera no próprio processo:

```powershell
$env:MCP_DEMO_TOKEN = (& .venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(32))")
.venv\Scripts\python.exe -m arcserve_mcp.server
```

Endpoint: `http://127.0.0.1:8002/mcp`. O cliente deve enviar `Authorization: Bearer <capacidade-gerada>`. Nunca grave a capacidade no repositório. O demo retorna um nó `backup.example.invalid` e listas vazias de jobs/dispositivos; isso é fixture, não inventário. Outros catálogos e qualquer restore retornam `disabled`.

`config.example.json` e `config.schema.json` descrevem somente o modo de laboratório com campos operacionais vazios. São documentação validável, **não são carregados pelo servidor**. Não há instruções de implantação ou configuração de backend real nesta edição.

## Validação e limites

Testes exercitam projeção/redação, paginação, rejeição de campos extras, limites inteiros, UUIDs canônicos, erros tipados e respostas sintéticas de recuperação. O protocolo MCP real é exercitado via ASGI em memória e um processo stdio local; ambos usam dados sintéticos. Resultado desta entrega: **49 testes passaram, sem skips**; o exemplo de configuração foi validado com `jsonschema`. Esses testes não comprovam conectividade Arcserve, disponibilidade de mídia, restore nem integridade de dados reais.

O modelo de ameaça inclui argumentos não confiáveis de ferramentas, campos sensíveis no backend, exceções internas e requisições de navegador. HTTP exige token não vazio, Host exato, recusa Origin e não expõe mensagens de erro internas. TLS e a separação broker/backend continuam responsabilidades de uma futura integração revisada; não há backend privilegiado aqui. Não exponha este laboratório na rede.

## Conteúdo e proveniência

`SOURCE-ALLOWLIST.json` enumera os arquivos de código/testes selecionados explicitamente. Nenhum diretório foi copiado por inteiro. Documentação operacional, evidências, dados restaurados, credenciais e configurações reais foram excluídos. Identificadores de fixtures são sintéticos. O manifesto lista arquivos reaproveitados; README, demo, testes de publicação e exemplos de configuração são novos.

## Licença

O código desta distribuição está sob [MIT](LICENSE), com autorização do titular. Dependências mantêm seus próprios termos. Este projeto é independente, não é produto oficial nem é endossado pela Arcserve; marcas e produtos pertencem aos respectivos titulares.
