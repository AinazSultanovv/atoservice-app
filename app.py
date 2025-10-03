from flask import Flask, render_template, request, redirect, url_for, flash
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, login_required, logout_user, current_user
from datetime import date, datetime, timedelta
from werkzeug.security import generate_password_hash, check_password_hash

app = Flask(__name__)
app.config['SECRET_KEY'] = 'autoservice-secret-key-2024'
import os
DATABASE_URL = os.environ.get('DATABASE_URL')
if DATABASE_URL and DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql://", 1)
app.config['SQLALCHEMY_DATABASE_URI'] = DATABASE_URL or 'sqlite:///database.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
db = SQLAlchemy(app)
login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = 'login'

# Промежуточная таблица: связь ремонта и мастеров
repair_workers = db.Table('repair_workers',
    db.Column('repair_id', db.Integer, db.ForeignKey('repair.id'), primary_key=True),
    db.Column('user_id', db.Integer, db.ForeignKey('user.id'), primary_key=True)
)

class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(50), unique=True, nullable=False)
    password = db.Column(db.String(100), nullable=False)
    role = db.Column(db.String(20), default='worker')
    repairs = db.relationship('Repair', secondary=repair_workers, back_populates='workers')

class Repair(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    date = db.Column(db.String(10), nullable=False)
    car_brand = db.Column(db.String(50), nullable=False)
    mileage = db.Column(db.Integer, nullable=True)
    amount = db.Column(db.Float, default=0.0)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    status = db.Column(db.String(20), default='completed')
    workers = db.relationship('User', secondary=repair_workers, back_populates='repairs')
    works = db.relationship('Work', back_populates='repair', cascade='all, delete-orphan')
    expenses = db.relationship('ExpenseItem', back_populates='repair', cascade='all, delete-orphan')

class Work(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    repair_id = db.Column(db.Integer, db.ForeignKey('repair.id'), nullable=False)
    description = db.Column(db.String(100), nullable=False)
    repair = db.relationship('Repair', back_populates='works')

class ExpenseItem(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    repair_id = db.Column(db.Integer, db.ForeignKey('repair.id'), nullable=False)
    name = db.Column(db.String(100), nullable=False)
    quantity = db.Column(db.Float, nullable=False, default=1.0)
    repair = db.relationship('Repair', back_populates='expenses')

# === НОВАЯ МОДЕЛЬ: Выплаты мастерам ===
class Payment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    master_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    amount = db.Column(db.Float, nullable=False)
    date = db.Column(db.String(10), nullable=False)
    comment = db.Column(db.String(200))

@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))

with app.app_context():
    db.create_all()
    if not User.query.filter_by(username='admin').first():
        admin = User(username='admin', password=generate_password_hash('admin'), role='admin')
        worker1 = User(username='brat', password=generate_password_hash('123'), role='worker')
        worker2 = User(username='naparnik', password=generate_password_hash('123'), role='worker')
        db.session.add(admin)
        db.session.add(worker1)
        db.session.add(worker2)
        db.session.commit()

def get_date_range(period):
    today = datetime.today().date()
    if period == 'today':
        return today, today
    elif period == 'week':
        return today - timedelta(days=7), today
    elif period == 'month':
        return today.replace(day=1), today
    else:
        return today, today

def has_oil_change(work_descriptions):
    oil_keywords = ['замена масла', 'масло двс', 'масло кпп', 'масло агрегат']
    return any(
        any(kw in desc.lower() for kw in oil_keywords)
        for desc in work_descriptions if desc
    )

# === Роуты ===
@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password']
        user = User.query.filter_by(username=username).first()
        if user and check_password_hash(user.password, password):
            login_user(user)
            return redirect(url_for('admin_report' if user.role == 'admin' else 'my_repairs'))
        else:
            flash('Неверный логин или пароль')
    return render_template('login.html')

@app.route('/logout')
@login_required
def logout():
    logout_user()
    return redirect(url_for('login'))

@app.route('/')
@login_required
def index():
    if current_user.role == 'admin':
        return redirect(url_for('admin_report'))
    else:
        return redirect(url_for('my_repairs'))

@app.route('/my_repairs')
@login_required
def my_repairs():
    if current_user.role != 'worker':
        return redirect(url_for('admin_report'))
    view = request.args.get('view', 'in_progress')
    if view not in ['in_progress', 'completed']:
        view = 'in_progress'
    query = Repair.query.join(repair_workers).filter(
        repair_workers.c.user_id == current_user.id,
        Repair.status == view
    ).order_by(Repair.date.desc())
    period = request.args.get('period')
    if view == 'completed' and period:
        start_date, end_date = get_date_range(period)
        query = query.filter(
            Repair.date >= start_date.strftime('%Y-%m-%d'),
            Repair.date <= end_date.strftime('%Y-%m-%d')
        )
    repairs = query.all()
    return render_template('my_repairs.html', repairs=repairs, view=view, period=period)

@app.route('/add_repair', methods=['GET', 'POST'])
@login_required
def add_repair():
    if current_user.role != 'worker':
        return redirect(url_for('admin_report'))

    workers = User.query.filter(User.id != current_user.id, User.role == 'worker').all()

    if request.method == 'POST':
        car_brand = request.form.get('car_brand', '').strip()
        mileage_str = request.form.get('mileage', '').strip()
        work_descriptions = [desc.strip() for desc in request.form.getlist('work_description[]') if desc.strip()]
        expense_names = [name.strip() for name in request.form.getlist('expense_name[]')]
        expense_qtys = request.form.getlist('expense_qty[]')
        second_worker_id = request.form.get('second_worker')

        # --- Валидация ---
        if not car_brand:
            flash('Марка машины обязательна!')
            return render_template('add_repair.html',
                workers=workers,
                car_brand=car_brand,
                mileage=mileage_str,
                work_descriptions=work_descriptions,
                expense_names=expense_names,
                expense_qtys=expense_qtys,
                second_worker_id=second_worker_id
            )


        try:
            mileage = int(mileage_str) if mileage_str else None
        except ValueError:
            flash('Пробег должен быть числом!')
            return render_template('add_repair.html',
                workers=workers,
                car_brand=car_brand,
                mileage=mileage_str,
                work_descriptions=work_descriptions,
                expense_names=expense_names,
                expense_qtys=expense_qtys,
                second_worker_id=second_worker_id
            )

        # Валидация расходников
        valid_expenses = []
        max_len = max(len(expense_names), len(expense_qtys))
        for i in range(max_len):
            name = expense_names[i] if i < len(expense_names) else ''
            qty = expense_qtys[i] if i < len(expense_qtys) else ''
            name = name.strip()
            qty = qty.strip()
            if name or qty:
                if not name:
                    flash('Укажите наименование расходника')
                    return render_template('add_repair.html',
                        workers=workers,
                        car_brand=car_brand,
                        mileage=mileage_str,
                        work_descriptions=work_descriptions,
                        expense_names=expense_names,
                        expense_qtys=expense_qtys,
                        second_worker_id=second_worker_id
                    )
                if not qty:
                    flash(f'Укажите количество для расходника "{name}"')
                    return render_template('add_repair.html',
                        workers=workers,
                        car_brand=car_brand,
                        mileage=mileage_str,
                        work_descriptions=work_descriptions,
                        expense_names=expense_names,
                        expense_qtys=expense_qtys,
                        second_worker_id=second_worker_id
                    )
                try:
                    float(qty)
                except ValueError:
                    flash(f'Некорректное количество для "{name}"')
                    return render_template('add_repair.html',
                        workers=workers,
                        car_brand=car_brand,
                        mileage=mileage_str,
                        work_descriptions=work_descriptions,
                        expense_names=expense_names,
                        expense_qtys=expense_qtys,
                        second_worker_id=second_worker_id
                    )
                valid_expenses.append((name, qty))

        # --- Сохранение ---
        today_str = date.today().strftime('%Y-%m-%d')
        repair = Repair(
            date=today_str,
            car_brand=car_brand,
            mileage=mileage,
            amount=0.0,
            created_by=current_user.id,
            status='in_progress'
        )
        db.session.add(repair)
        db.session.flush()

        repair.workers.append(current_user)
        if second_worker_id:
            second_worker = User.query.get(int(second_worker_id))
            if second_worker and second_worker.role == 'worker':
                repair.workers.append(second_worker)

        for desc in work_descriptions:
            db.session.add(Work(description=desc, repair=repair))

        for name, qty in valid_expenses:
            db.session.add(ExpenseItem(name=name, quantity=float(qty), repair=repair))

        db.session.commit()
        flash('Ремонт добавлен!')
        return redirect(url_for('my_repairs'))

    return render_template('add_repair.html', workers=workers)

@app.route('/edit_repair/<int:id>', methods=['GET', 'POST'])
@login_required
def edit_repair(id):
    repair = Repair.query.get_or_404(id)
    if current_user.role == 'worker' and current_user not in repair.workers:
        flash('Нет доступа')
        return redirect(url_for('my_repairs'))

    workers = User.query.filter(User.id != current_user.id, User.role == 'worker').all()

    if request.method == 'POST':
        car_brand = request.form.get('car_brand', '').strip()
        mileage_str = request.form.get('mileage', '').strip()
        work_descriptions = [desc.strip() for desc in request.form.getlist('work_description[]') if desc.strip()]
        expense_names = [name.strip() for name in request.form.getlist('expense_name[]')]
        expense_qtys = request.form.getlist('expense_qty[]')
        second_worker_id = request.form.get('second_worker')

        # --- Валидация (БЕЗ изменения БД!) ---
        if not car_brand:
            flash('Марка машины обязательна!')
            return render_template('add_repair.html',
                repair=repair, workers=workers,
                car_brand=car_brand,
                mileage=mileage_str,
                work_descriptions=work_descriptions,
                expense_names=expense_names,
                expense_qtys=expense_qtys,
                second_worker_id=second_worker_id
            )

        if has_oil_change(work_descriptions) and not mileage_str:
            flash('При замене масла обязательно укажите пробег!')
            return render_template('add_repair.html',
                repair=repair, workers=workers,
                car_brand=car_brand,
                mileage=mileage_str,
                work_descriptions=work_descriptions,
                expense_names=expense_names,
                expense_qtys=expense_qtys,
                second_worker_id=second_worker_id
            )

        try:
            mileage = int(mileage_str) if mileage_str else None
        except ValueError:
            flash('Пробег должен быть числом!')
            return render_template('add_repair.html',
                repair=repair, workers=workers,
                car_brand=car_brand,
                mileage=mileage_str,
                work_descriptions=work_descriptions,
                expense_names=expense_names,
                expense_qtys=expense_qtys,
                second_worker_id=second_worker_id
            )

        # Валидация расходников
        valid_expenses = []
        max_len = max(len(expense_names), len(expense_qtys))
        for i in range(max_len):
            name = expense_names[i] if i < len(expense_names) else ''
            qty = expense_qtys[i] if i < len(expense_qtys) else ''
            name = name.strip()
            qty = qty.strip()
            if name or qty:
                if not name:
                    flash('Укажите наименование расходника')
                    return render_template('add_repair.html',
                        repair=repair, workers=workers,
                        car_brand=car_brand,
                        mileage=mileage_str,
                        work_descriptions=work_descriptions,
                        expense_names=expense_names,
                        expense_qtys=expense_qtys,
                        second_worker_id=second_worker_id
                    )
                if not qty:
                    flash(f'Укажите количество для расходника "{name}"')
                    return render_template('add_repair.html',
                        repair=repair, workers=workers,
                        car_brand=car_brand,
                        mileage=mileage_str,
                        work_descriptions=work_descriptions,
                        expense_names=expense_names,
                        expense_qtys=expense_qtys,
                        second_worker_id=second_worker_id
                    )
                try:
                    float(qty)
                except ValueError:
                    flash(f'Некорректное количество для "{name}"')
                    return render_template('add_repair.html',
                        repair=repair, workers=workers,
                        car_brand=car_brand,
                        mileage=mileage_str,
                        work_descriptions=work_descriptions,
                        expense_names=expense_names,
                        expense_qtys=expense_qtys,
                        second_worker_id=second_worker_id
                    )
                valid_expenses.append((name, qty))

        # --- Только теперь меняем БД! ---
        repair.car_brand = car_brand
        repair.mileage = mileage

        repair.workers.clear()
        repair.workers.append(current_user)
        if second_worker_id:
            second_worker = User.query.get(int(second_worker_id))
            if second_worker and second_worker.role == 'worker':
                repair.workers.append(second_worker)

        # Удаляем СТАРЫЕ работы и расходники
        Work.query.filter_by(repair_id=repair.id).delete()
        ExpenseItem.query.filter_by(repair_id=repair.id).delete()

        # Добавляем НОВЫЕ
        for desc in work_descriptions:
            db.session.add(Work(description=desc, repair=repair))
        for name, qty in valid_expenses:
            db.session.add(ExpenseItem(name=name, quantity=float(qty), repair=repair))

        db.session.commit()
        flash('Ремонт обновлён!')
        return redirect(url_for('my_repairs'))

    # GET-запрос
    other_worker = None
    for w in repair.workers:
        if w.id != current_user.id:
            other_worker = w
            break
    return render_template('add_repair.html', repair=repair, workers=workers, other_worker=other_worker)

@app.route('/delete_repair/<int:id>')
@login_required
def delete_repair(id):
    repair = Repair.query.get_or_404(id)
    if current_user.role == 'worker' and current_user not in repair.workers:
        flash('Нет доступа')
        return redirect(url_for('my_repairs'))
    db.session.delete(repair)
    db.session.commit()
    flash('Ремонт удалён')
    return redirect(url_for('my_repairs'))

@app.route('/complete_repair/<int:id>')
@login_required
def complete_repair(id):
    repair = Repair.query.get_or_404(id)
    if current_user.role == 'worker' and current_user not in repair.workers:
        flash('Нет доступа')
        return redirect(url_for('my_repairs'))
    repair.status = 'completed'
    db.session.commit()
    flash('Ремонт завершён!')
    return redirect(url_for('my_repairs'))

@app.route('/my_income')
@login_required
def my_income():
    if current_user.role != 'worker':
        return redirect(url_for('admin_report'))
    period = request.args.get('period', 'today')
    custom_start = request.args.get('custom_start')
    custom_end = request.args.get('custom_end')
    if custom_start and custom_end:
        start_date = datetime.strptime(custom_start, '%Y-%m-%d').date()
        end_date = datetime.strptime(custom_end, '%Y-%m-%d').date()
    else:
        start_date, end_date = get_date_range(period)
    repairs = Repair.query.join(repair_workers).filter(
        repair_workers.c.user_id == current_user.id,
        Repair.date >= start_date.strftime('%Y-%m-%d'),
        Repair.date <= end_date.strftime('%Y-%m-%d')
    ).all()
    total_income = 0
    income_details = []
    for r in repairs:
        workers_in_repair = [w for w in r.workers if w.role == 'worker']
        if not workers_in_repair:
            continue
        share = r.amount / len(workers_in_repair)
        total_income += share
        income_details.append({'repair': r, 'my_share': share})
    return render_template('my_income.html',
        total_income=total_income,
        income_details=income_details,
        period=period,
        custom_start=custom_start,
        custom_end=custom_end
    )

# === Админка ===
@app.route('/admin')
@login_required
def admin_report():
    if current_user.role != 'admin':
        return redirect(url_for('my_repairs'))
    status_filter = request.args.get('status', 'all')
    master_id = request.args.get('master', 'all')
    if status_filter == 'all':
        query = Repair.query
    else:
        period = request.args.get('period', 'today')
        if period == 'all_time':
            query = Repair.query
        else:
            custom_start = request.args.get('custom_start')
            custom_end = request.args.get('custom_end')
            if custom_start and custom_end:
                start_date = datetime.strptime(custom_start, '%Y-%m-%d').date()
                end_date = datetime.strptime(custom_end, '%Y-%m-%d').date()
            else:
                start_date, end_date = get_date_range(period)
            query = Repair.query.filter(
                Repair.date >= start_date.strftime('%Y-%m-%d'),
                Repair.date <= end_date.strftime('%Y-%m-%d')
            )
    query = query.order_by(Repair.date.desc())
    if status_filter == 'in_progress':
        query = query.filter(Repair.status == 'in_progress')
    elif status_filter == 'completed':
        query = query.filter(Repair.status == 'completed')
    if master_id != 'all':
        query = query.join(repair_workers).filter(repair_workers.c.user_id == int(master_id))
    repairs = query.all()
    income = {}
    for repair in repairs:
        if repair.status == 'completed':
            workers_in_repair = [w for w in repair.workers if w.role == 'worker']
            if workers_in_repair:
                share = repair.amount / len(workers_in_repair)
                for worker in workers_in_repair:
                    income[worker.username] = income.get(worker.username, 0) + share
    masters = User.query.filter_by(role='worker').all()
    return render_template('admin_report.html',
        repairs=repairs,
        income=income,
        status_filter=status_filter,
        master_id=master_id,
        period=request.args.get('period', 'today'),
        masters=masters
    )

@app.route('/set_amount/<int:id>', methods=['GET', 'POST'])
@login_required
def set_amount(id):
    if current_user.role != 'admin':
        return redirect(url_for('my_repairs'))
    repair = Repair.query.get_or_404(id)
    if request.method == 'POST':
        amount_str = request.form.get('amount')
        try:
            amount = float(amount_str)
        except ValueError:
            flash('Сумма должна быть числом!')
            return redirect(url_for('set_amount', id=id))
        repair.amount = amount
        db.session.commit()
        flash('Сумма установлена!')
        return redirect(url_for('admin_report'))
    return render_template('set_amount.html', repair=repair)

@app.route('/masters')
@login_required
def masters_list():
    if current_user.role != 'admin':
        return redirect(url_for('my_repairs'))
    masters = User.query.filter_by(role='worker').all()
    return render_template('masters.html', masters=masters)

@app.route('/add_master', methods=['GET', 'POST'])
@login_required
def add_master():
    if current_user.role != 'admin':
        return redirect(url_for('my_repairs'))
    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password']
        if User.query.filter_by(username=username).first():
            flash('Мастер с таким именем уже существует!')
        else:
            user = User(
                username=username,
                password=generate_password_hash(password),
                role='worker'
            )
            db.session.add(user)
            db.session.commit()
            flash('Мастер добавлен!')
            return redirect(url_for('masters_list'))
    return render_template('add_master.html')

@app.route('/delete_master/<int:id>')
@login_required
def delete_master(id):
    if current_user.role != 'admin':
        return redirect(url_for('masters_list'))
    user = User.query.get_or_404(id)
    if user.role != 'worker':
        flash('Нельзя удалить админа!')
        return redirect(url_for('masters_list'))
    db.session.delete(user)
    db.session.commit()
    flash('Мастер удалён!')
    return redirect(url_for('masters_list'))

@app.route('/admin_income')
@login_required
def admin_income():
    if current_user.role != 'admin':
        return redirect(url_for('my_repairs'))
    
    master_id = request.args.get('master', 'all')
    period = request.args.get('period', 'today')
    custom_start = request.args.get('custom_start')
    custom_end = request.args.get('custom_end')
    
    if custom_start and custom_end:
        start_date = datetime.strptime(custom_start, '%Y-%m-%d').date()
        end_date = datetime.strptime(custom_end, '%Y-%m-%d').date()
    else:
        start_date, end_date = get_date_range(period)
    
    query = Repair.query.filter(
        Repair.status == 'completed',
        Repair.date >= start_date.strftime('%Y-%m-%d'),
        Repair.date <= end_date.strftime('%Y-%m-%d')
    )
    
    if master_id != 'all':
        query = query.join(repair_workers).filter(repair_workers.c.user_id == int(master_id))
    
    repairs = query.all()

    # === НОВАЯ ЛОГИКА РАСПРЕДЕЛЕНИЯ ДОХОДОВ ===
    income_workers = {}
    income_admin = 0.0

    for repair in repairs:
        if repair.amount <= 0:
            continue
        # Админ получает 50%
        admin_share = repair.amount * 0.5
        income_admin += admin_share

        # Мастера делят оставшиеся 50%
        workers_in_repair = [w for w in repair.workers if w.role == 'worker']
        if workers_in_repair:
            worker_total_share = repair.amount * 0.5
            per_worker = worker_total_share / len(workers_in_repair)
            for worker in workers_in_repair:
                income_workers[worker.username] = income_workers.get(worker.username, 0) + per_worker

    masters = User.query.filter_by(role='worker').all()
    
    return render_template('admin_income.html',
        repairs=repairs,
        income_workers=income_workers,
        income_admin=income_admin,
        period=period,
        master_id=master_id,
        custom_start=custom_start,
        custom_end=custom_end,
        masters=masters
    )

@app.route('/master/<int:master_id>')
@login_required
def master_detail(master_id):
    if current_user.role != 'admin':
        return redirect(url_for('my_repairs'))
    master = User.query.get_or_404(master_id)
    if master.role != 'worker':
        flash('Это не мастер!')
        return redirect(url_for('masters_list'))
    repairs = Repair.query.join(repair_workers).filter(repair_workers.c.user_id == master_id).all()
    return render_template('master_detail.html', master=master, repairs=repairs)



# === Роут для выплат ===
@app.route('/master/<int:master_id>/payout', methods=['GET', 'POST'])
@login_required
def master_payout(master_id):
    if current_user.role != 'admin':
        return redirect(url_for('my_repairs'))
    
    master = User.query.get_or_404(master_id)
    if master.role != 'worker':
        flash('Это не мастер!')
        return redirect(url_for('masters_list'))

    # Получаем период
    period = request.args.get('period', 'all_time')  # по умолчанию "За всё время"
    custom_start = request.args.get('custom_start')
    custom_end = request.args.get('custom_end')

    if period == 'all_time':
        # За всё время — без ограничений
        start_date = date(1970, 1, 1)
        end_date = date.today()
    elif custom_start and custom_end:
        # Произвольный период (только если обе даты заданы)
        start_date = datetime.strptime(custom_start, '%Y-%m-%d').date()
        end_date = datetime.strptime(custom_end, '%Y-%m-%d').date()
    else:
        # Стандартные периоды: week, month, today
        start_date, end_date = get_date_range(period)

    # Доход за период
    repairs = Repair.query.join(repair_workers).filter(
        repair_workers.c.user_id == master_id,
        Repair.status == 'completed',
        Repair.date >= start_date.strftime('%Y-%m-%d'),
        Repair.date <= end_date.strftime('%Y-%m-%d')
    ).all()

    total_income = 0
    for r in repairs:
        workers = [w for w in r.workers if w.role == 'worker']
        if workers:
            total_income += r.amount / len(workers)

    # Выплаты за период
    payments = Payment.query.filter(
        Payment.master_id == master_id,
        Payment.date >= start_date.strftime('%Y-%m-%d'),
        Payment.date <= end_date.strftime('%Y-%m-%d')
    ).order_by(Payment.date.desc()).all()

    total_paid = sum(p.amount for p in payments)
    balance = total_income - total_paid

    # Обработка выплаты
    if request.method == 'POST':
        amount_str = request.form.get('amount')
        comment = request.form.get('comment', '').strip()
        try:
            amount = float(amount_str)
        except (ValueError, TypeError):
            flash('Сумма должна быть числом!')
            return redirect(url_for('master_payout', master_id=master_id, period=period, custom_start=custom_start, custom_end=custom_end))
        
        if amount <= 0:
            flash('Сумма должна быть положительной!')
            return redirect(url_for('master_payout', master_id=master_id, period=period, custom_start=custom_start, custom_end=custom_end))

        # Создаём выплату
        payment = Payment(
            master_id=master_id,
            amount=amount,
            date=date.today().strftime('%Y-%m-%d'),
            comment=comment
        )
        db.session.add(payment)
        db.session.commit()
        flash(f'Выплачено {amount} руб мастеру {master.username}!')
        return redirect(url_for('master_payout', master_id=master_id, period=period, custom_start=custom_start, custom_end=custom_end))

    return render_template('master_payout.html',
        master=master,
        repairs=repairs,
        total_income=total_income,
        total_paid=total_paid,
        balance=balance,
        payments=payments,
        period=period,
        custom_start=custom_start,
        custom_end=custom_end,
        start_date=start_date,
        end_date=end_date
    )

if __name__ == '__main__':
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False)