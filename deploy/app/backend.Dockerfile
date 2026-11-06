# 后端镜像：直接装宿主机构建好的 jar（jOOQ 代码生成要连一个跑过 Flyway 的 PostgreSQL，不适合在镜像里构建）。
# 构建前先在仓库根目录：docker compose up -d && ./mvnw -B -DskipTests package（见 deploy/app/README.md）
FROM eclipse-temurin:21-jre

# rss_articles.publish_date 等是不带时区的 timestamp，Java 按系统默认时区写、Agent 按北京时间读：必须是 Asia/Shanghai
ENV TZ=Asia/Shanghai \
    JAVA_TOOL_OPTIONS="-Duser.timezone=Asia/Shanghai -XX:MaxRAMPercentage=75"

RUN apt-get update && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --system --uid 10001 --home-dir /app kurumi
WORKDIR /app
COPY --chown=kurumi target/Kurumistock-0.0.1-SNAPSHOT.jar /app/app.jar
USER kurumi
EXPOSE 8080
ENTRYPOINT ["java", "-jar", "/app/app.jar"]
