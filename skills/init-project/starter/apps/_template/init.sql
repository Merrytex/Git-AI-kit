-- Only runs when this project's postgres volume is first initialized.
\getenv db POSTGRES_DB
\getenv app_password APP_DB_PASSWORD
CREATE ROLE api_user LOGIN PASSWORD :'app_password';
CREATE SCHEMA :"db" AUTHORIZATION api_user;
ALTER ROLE api_user IN DATABASE :"db" SET search_path TO :"db";
