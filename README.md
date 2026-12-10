# ЛР2. Запуск із термінала Ubuntu

## Файли

`inventory.py` виконує інвентаризацію та моніторинг. `check_transition.py` перевіряє зміну стану між CLI та API, а `requirements.txt` фіксує залежності контролера. У `stand/` є базовий Compose-файл, перевизначення для перевірки відсутнього порту, конфігурація й Dockerfile nginx, Dockerfile застосунку Flask, його код і залежності. Штатні `inventory.json`, `report.csv` та `monitoring.csv` лежать у корені. Повторні аудити містяться в `checks/publishing/`, `checks/no-proxy/` та `checks/restored/`. Знімки екрана, схема, графік і журнал термінала збережено в `evidence-wsl/`.

## Стенд

Windows Terminal → Ubuntu 20.04.6 / WSL 2 → SSH на Debian 13.5, порт 22245 → Docker CLI та Unix-сокет рушія Docker Desktop. Nginx доступний з Ubuntu за адресою 127.0.0.1:18082. Redis і Flask збережено з ЛР1, для nginx створено образ `lr2-proxy:1.0` на базі початкового образу з тим самим `nginx.conf`. BuildKit передає вміст файлу з Debian під час збирання. Завдяки цьому рушій може запустити контейнер без доступу до шляху `/mnt/d` у файловій системі Debian.

З кореня проєкту в Ubuntu, якщо цей самий каталог змонтований на Debian за тим самим шляхом:

    remote() { ssh -p 22245 hlib@127.0.0.1 "$@"; }
    compose_file="$PWD/stand/compose.yml"
    compose="docker compose -p lr2 -f '$compose_file'"

    remote 'mkdir -p ~/.lr2-docker-config && export DOCKER_CONFIG="$HOME/.lr2-docker-config"; '"$compose build proxy"
    remote "$compose up -d --no-build"
    remote "$compose ps"

    python3 -m venv ~/.venvs/lr2
    source ~/.venvs/lr2/bin/activate
    pip install -r requirements.txt
    python inventory.py
    python -u inventory.py --interval 4 --count 14

Якщо образу `lab1-app:1.0` ще немає, зберіть через SSH обидва образи командою з `build proxy app`. Окремий `DOCKER_CONFIG` на Debian використовує публічні базові образи без залежності від Windows credential helper. Після редагування `nginx.conf` повторіть збирання `proxy` і запустіть його через Compose. Сценарій `check_transition.py` прив’язано до навчального стенда. Основна утиліта приймає `--ssh ssh://user@host:port`, `--project`, `--url`, `--interval` (секунди) та `--count` (кількість проб). Без `--interval` виконується разовий аудит. Якщо вказати інтервал і пропустити `--count`, моніторинг триває до переривання. Для віддаленого хоста з loopback-прив’язкою проксі відкрийте локальний SSH-тунель до порту 18082.

## Доступ

Користувач SSH повинен мати доступ до Docker. Ключ хоста звіряють через довірену локальну консоль, відкритий ключ користувача встановлюють на сервері, приватний ключ залишається в ~/.ssh контролера. На підготовленій машині встановлено локальний адаптер CLI та плагін Compose. Після перезапуску WSL каталог /run буде очищено. Для відновлення виконайте:

    # Debian, root, після запуску Docker Desktop
    install -d -m 755 /run/lr2-lab /run/sshd
    systemd-run --unit=lr2-engine-relay --collect /usr/bin/socat UNIX-LISTEN:/run/lr2-lab/engine.sock,fork,group=docker,mode=0660 UNIX-CONNECT:/mnt/wsl/docker-desktop/shared-sockets/guest-services/docker.proxy.sock

Файл /run/lr2-lab/authorized_keys має містити відкритий ключ Ubuntu-користувача (вміст ~/.ssh/id_ed25519.pub), власник root, права 0644. На Debian запустіть:

    /usr/sbin/sshd -p 22245 -o ListenAddress=127.0.0.1 -o PasswordAuthentication=no -o AuthorizedKeysFile=/run/lr2-lab/authorized_keys -o PidFile=/run/lr2-lab/sshd.pid

Локальний адаптер Debian /usr/local/bin/docker:

    #!/bin/sh
    exec /mnt/wsl/docker-desktop/cli-tools/usr/bin/docker --host unix:///run/lr2-lab/engine.sock "$@"

Адаптер виконуваний. Плагіни `docker-compose` та `docker-buildx` у `/usr/local/lib/docker/cli-plugins/` посилаються на однойменні бінарні файли в `/mnt/wsl/docker-desktop/cli-tools/usr/local/lib/docker/cli-plugins/`. Шляхи до службових сокетів залежать від версії Desktop. На Linux-вузлі з власним Engine придатний штатний Docker CLI.

## Відмова і повторний контроль

В іншій вкладці Ubuntu під час моніторингу:

    remote "$compose stop db"
    # Дочекатися кількох проб HTTP 500.
    remote "$compose start db"

Окремий тест розбіжності між опитуваннями виконує python check_transition.py. Наявний контейнер БД зупиняється та знову запускається. Основний аудит завершується з кодом 1 при порушенні. Для перевірки публікації портів використано одноразовий контейнер сервісу db:

    remote "$compose run -d --name lr2-publish-test -p 127.0.0.1::6379 db"
    mkdir -p checks/publishing
    (cd checks/publishing && python ../../inventory.py)
    remote 'docker rm -f lr2-publish-test'

Для перевірки відсутнього порту тимчасово відтворіть лише proxy без секції `ports`. Аудит має повідомити про відсутню публікацію та завершитися кодом 1. Потім відновіть базову конфігурацію:

    override="$PWD/stand/compose.no-publish.yml"
    remote "$compose -f '$override' up -d --no-deps --force-recreate proxy"
    mkdir -p checks/no-proxy
    (cd checks/no-proxy && python ../../inventory.py)
    remote "$compose up -d --no-deps --force-recreate proxy"
    mkdir -p checks/restored
    (cd checks/restored && python ../../inventory.py)

Кожний запуск перезаписує inventory.json і report.csv у робочому каталозі. monitoring.csv поповнюється. Щоб зберегти початкові вимірювання, для наступної серії виберіть новий робочий каталог і викликайте скрипт за повним шляхом. Зупинка трьох сервісів:

    remote "$compose stop"
