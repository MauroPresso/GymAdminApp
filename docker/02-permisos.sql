-- Se ejecuta solo la primera vez que arranca el volumen de MySQL.
CREATE USER IF NOT EXISTS 'gymadmin'@'%' IDENTIFIED BY 'gym_local';
GRANT ALL PRIVILEGES ON gymadmin.* TO 'gymadmin'@'%';
GRANT ALL PRIVILEGES ON gymadmin_test.* TO 'gymadmin'@'%';
FLUSH PRIVILEGES;
