SELECT a.account_balance FROM user_assets a JOIN users u ON u.user_id = a.user_id WHERE u.username = 'eval_alice';
