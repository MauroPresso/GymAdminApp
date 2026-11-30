# syntax=docker/dockerfile:1
# --- Etapa 1: compilar, hacer el enhancement JDO y correr las pruebas unitarias ---
FROM maven:3.9-eclipse-temurin-17 AS build
WORKDIR /app
COPY pom.xml .
RUN mvn -B -q dependency:go-offline
COPY src ./src
RUN mvn -B clean verify

# --- Etapa 2: imagen liviana para ejecutar ---
FROM eclipse-temurin:17-jre
WORKDIR /app
RUN useradd --system --uid 10001 gym
COPY --from=build /app/target/gymadmin-1.0.0-SNAPSHOT.jar app.jar
USER gym
# Dentro del contenedor la app tiene que escuchar en todas las interfaces.
ENV GYM_ADDRESS=0.0.0.0 \
    GYM_PORT=8080 \
    TZ=America/Argentina/Buenos_Aires
EXPOSE 8080
ENTRYPOINT ["java", "-jar", "/app/app.jar"]
