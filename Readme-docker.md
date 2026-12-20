docker build
docker run
docker stop/start/restart
docker ps
docker ps --format "{{.Names}}"
docker logs -f containername or containerid (live streaming)
--since 10m (logs for past 10 min)
-t (timestamped logs)
(--tail 50) last 50 lines
docker rm -f my-app - forcefully remove a running one
docker exec my-app ps aux
docker images
docker rmi myimage:latest
docker pull image:tag
docker push registry/image:tag
docker ps --filter "label!=io.kubernetes.pod.namespace=kube-system" (get only our pods running in namespace other than kube-system)
docker ps --format "table {{.ID}}\t{{.Image}}\t{{.Status}}\t{{.Names}}" -> get output in table format
docker compose up -d --build
docker compose down -v - volumes also wiped down
docker compose logs -f web

WORKDIR - cd
EXPOSE - hostport:containerport
COPY
RUN - run commands during docker build
ENTRYPOINT - run commands during docker run. any argument passed from docker run can be appended as argument to ENTRYPOINT. cannot be replaced at runtime
CMD - run commands during docker run. can be replaced completely as runtime. can be used to pass arguments to ENTRYPOINT or the complete starup command

eg.
FROM alpine
ENTRYPOINT ["ping"]
CMD ["localhost"]
• docker run my-image runs ping localhost (uses the CMD default).
• docker run my-image google.com runs ping google.com (overrides CMD, keeps ENTRYPOINT).

SHELL MODE: (without square bracket)
CMD node app.js  -> docker run converts to /bin/sh -c "node app.js" and so SIGNALS are not passed to your app as sh runs as PID 1 and ur app runs as child process. Usually when SIGTERM is passed on docker stop, signal is not forwarded by shell to our add and app is killed after 10 sec with SIGKILL. 
advatage:  It gives you environment variable expansion ($VAR), pipes (|), redirections, and command chaining (&&). we can use RUN to do the same during build time.

EXEC MODE: (with square bracket)
CMD ["node","app.js"]  -> docker runs node app.js directly without shell. Signal handling on docker stop is possible for graceful exit. app is run as PID 1. 
Dis-advatnage - cannot be used to expand env var, pipe | for command chaining and && for multi command execution

Mitigation of disadvantages:
1. CMD ["sh", "-c", "exec my-app --port $PORT"] - to make my-app run as PID 1
2. end an entrypoint script with exec "$@" - to run the setup commands in shell mode that needs $ or | or & and run the commands overriden from docker run command in exec mode which then runs as PID 1
#!/bin/sh
# Run setup steps first
echo "Starting app on port $PORT..."

# Hand over PID 1 to whatever CMD was passed
exec "$@"




docker compose up -d

docker compose doesn't need dockerfile always especially if it uses pre-built images from registry
If you want to build your custom image from source code use build key instead of image key in docker-compose.yml
services:
  web:
    build: .
    ports:
      - "8000:8000"

docker run --rm --network host \
  -e AWS_ACCESS_KEY_ID=local \
  -e AWS_SECRET_ACCESS_KEY=local \
  -e AWS_DEFAULT_REGION=us-east-1 \
  amazon/aws-cli dynamodb list-tables --endpoint-url http://localhost:8000

docker logs -f dynamodb-local
docker ps
docker stop dynamodb-local

docker run arguments:
--rm - one off container that exits (useful for running a ephemeral container with inline commands to be executed. deleted once the cli or command finishes or exits)
-d - run in detached mode without blocking the terminal
-e - to define the env variables
--name - name of the container
--network - attach a custom bridge network
-p - host port: container port
imagename:tage - has no argument
everything after image name - appended as argument to the entrypoint command or replacing the image's default cmd



by default docker runs each container in isolated sandbox. Another container cannot identify a container running with port forwarded to 8000. 
So we use network modes:
1. Host - host ip:host port 
2. Bridge - use internal ips starting from 172.17.0.2 if ur subnet is 172.17.0.0/16 (first ip is allocated to ur virtual network interface on ur host which acts as router for ur containers) - but not static. depends on the order of starting the container.
3. custom bridge share same network and they identify each container with container name (docker compose creates custom bridge for all services in ur file) - sounds like dns resolution

how to create custom bridge?
1. docker network create local-dev
2. docker run -d --name dynamodb-local --network local-dev -p 8000:8000 amazon/dynamodb-local


docker inspect -f '{{range.NetworkSettings.Networks}}{{.IPAddress}}{{end}}' dynamodb-local -> inspect into ur container to get the ip address


