-- Создаём временные таблицы для переноса
CREATE TEMP TABLE temp_repair AS SELECT * FROM repair;
CREATE TEMP TABLE temp_work AS SELECT * FROM work;
CREATE TEMP TABLE temp_expense AS SELECT * FROM expenseitem;
CREATE TEMP TABLE temp_repair_workers AS SELECT * FROM repair_workers;

-- Удаляем старые данные (если нужно)
-- DELETE FROM repair;
-- DELETE FROM work;
-- DELETE FROM expenseitem;
-- DELETE FROM repair_workers;

-- Вставляем ремонты
INSERT INTO repair (date, car_brand, mileage, amount, created_by, status)
SELECT date, car_brand, mileage, amount, created_by, status FROM temp_repair;

-- Вставляем работы
INSERT INTO work (repair_id, description)
SELECT repair_id, description FROM temp_work;

-- Вставляем расходники
INSERT INTO expenseitem (repair_id, name, quantity)
SELECT repair_id, name, quantity FROM temp_expense;

-- Вставляем связи ремонтов с мастерами
INSERT INTO repair_workers (repair_id, user_id)
SELECT repair_id, user_id FROM temp_repair_workers;
