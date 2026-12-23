SELECT m.id, a.code, b.code, m.quantity
FROM stock_move m
JOIN stock_location a ON a.id = m.from_location
JOIN stock_location b ON b.id = m.to_location
WHERE m.state = 'done'
ORDER BY m.id;
