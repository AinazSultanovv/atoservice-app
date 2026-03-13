from flask import Flask, render_template, request, redirect, url_for, flash
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, login_required, logout_user, current_user
from datetime import date, datetime, timedelta
from werkzeug.security import generate_password_hash, check_password_hash
from sqlalchemy.orm import joinedload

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
    scheduled_date = db.Column(db.String(10), nullable=True, default=lambda: date.today().strftime('%Y-%m-%d'))
    scheduled_time = db.Column(db.String(5), nullable=True)
    recommendations = db.Column(db.Text, nullable=True)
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

def format_date_ru(date_str):
    """Преобразует 'YYYY-MM-DD' → 'DD.MM.YYYY'"""
    if not date_str:
        return ''
    try:
        d = datetime.strptime(date_str, '%Y-%m-%d')
        return d.strftime('%d.%m.%Y')
    except ValueError:
        return date_str

@app.template_filter('ru_date')
def ru_date_filter(date_str):
    return format_date_ru(date_str)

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
    if view not in ['in_progress', 'completed', 'upcoming']:
        view = 'in_progress'

    # Инициализируем query пустым запросом
    query = Repair.query.filter(Repair.id < 0)

    today = datetime.today().date()

    if view == 'in_progress':
        from sqlalchemy import or_, and_
        query = Repair.query.filter(Repair.status == 'in_progress')
        query = query.filter(
            or_(
                Repair.workers.any(User.id == current_user.id),  # мои ремонты — всегда в работе
                and_(
                    ~Repair.workers.any(),  # свободные ремонты
                    or_(
                        Repair.scheduled_date.is_(None),
                        Repair.scheduled_date <= today.strftime('%Y-%m-%d')
                    )
                )
            )
        )
        query = query.order_by(Repair.date.desc())

    elif view == 'upcoming':
        # Предстоящие: scheduled_date > завтра
        query = Repair.query.filter(
            Repair.status == 'in_progress',
            Repair.scheduled_date > today.strftime('%Y-%m-%d')
        )

        # Только ремонты без мастеров (свободные)
        query = query.filter(~Repair.workers.any())
        query = query.order_by(Repair.scheduled_date.asc())  # сначала ранние

    elif view == 'completed':
        query = Repair.query.join(repair_workers).filter(
            repair_workers.c.user_id == current_user.id,
            Repair.status == 'completed'
        ).order_by(Repair.date.desc())

    # Для других view (например, 'income') остаётся пустой запрос

    repairs = query.all()
    return render_template('my_repairs.html', repairs=repairs, view=view)

@app.route('/add_repair', methods=['GET', 'POST'])
@login_required
def add_repair():
    # Админ видит всех мастеров, мастер — только других мастеров
    if current_user.role == 'admin':
        workers = User.query.filter_by(role='worker').all()
    else:
        workers = User.query.filter(User.id != current_user.id, User.role == 'worker').all()

    # Поддержка предзаполнения даты из календаря
    prefill_date = request.args.get('date')
    if prefill_date:
        try:
            datetime.strptime(prefill_date, '%Y-%m-%d')
        except ValueError:
            prefill_date = None

    if request.method == 'POST':
        car_brand = request.form.get('car_brand', '').strip()
        mileage_str = request.form.get('mileage', '').strip()
        work_descriptions = [desc.strip() for desc in request.form.getlist('work_description[]') if desc.strip()]
        expense_names = [name.strip() for name in request.form.getlist('expense_name[]')]
        expense_qtys = request.form.getlist('expense_qty[]')
        second_worker_id = request.form.get('second_worker')
        recommendations = request.form.get('recommendations', '').strip()

        # Обработка даты заезда
        scheduled_date = request.form.get('scheduled_date', '').strip()
        scheduled_time = request.form.get('scheduled_time', '').strip() or None
        if current_user.role == 'admin':
            if not scheduled_date:
                scheduled_date = date.today().strftime('%Y-%m-%d')
                repair.scheduled_time = scheduled_time
        else:
            # Мастер всегда создаёт на сегодня
            scheduled_date = date.today().strftime('%Y-%m-%d')

        # Валидация расходников
        valid_expenses = []
        max_len = max(len(expense_names), len(expense_qtys))
        for i in range(max_len):
            name = expense_names[i].strip() if i < len(expense_names) else ''
            qty = expense_qtys[i].strip() if i < len(expense_qtys) else ''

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
                        second_worker_id=second_worker_id,
                        recommendations=recommendations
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
                        second_worker_id=second_worker_id,
                        recommendations=recommendations
                    )
                try:
                    qty_float = float(qty)
                    if qty_float <= 0:
                        raise ValueError()
                except ValueError:
                    flash(f'Некорректное количество для "{name}"')
                    return render_template('add_repair.html',
                        workers=workers,
                        car_brand=car_brand,
                        mileage=mileage_str,
                        work_descriptions=work_descriptions,
                        expense_names=expense_names,
                        expense_qtys=expense_qtys,
                        second_worker_id=second_worker_id,
                        recommendations=recommendations
                    )
                valid_expenses.append((name, qty_float))

        # --- Сохранение ---
        repair = Repair(
            date=scheduled_date,          # ← отображаемая дата = дата заезда
            scheduled_date=scheduled_date, # ← для логики "предстоящих"
            scheduled_time=scheduled_time,
            car_brand=car_brand,
            mileage=mileage_str,
            amount=0.0,
            created_by=current_user.id,
            status='in_progress',
            recommendations=recommendations or None
        )
        db.session.add(repair)
        db.session.flush()

        # ⭐ Админ НЕ добавляется как мастер
        if current_user.role == 'worker':
            repair.workers.append(current_user)

        # Добавляем второго мастера, если выбран
        if second_worker_id and current_user.role == 'worker':
            second_worker = User.query.get(int(second_worker_id))
            if second_worker and second_worker.role == 'worker':
                repair.workers.append(second_worker)

        # Админ может назначить одного мастера при создании
        if current_user.role == 'admin' and second_worker_id:
            worker = User.query.get(int(second_worker_id))
            if worker and worker.role == 'worker':
                repair.workers.append(worker)

        for desc in work_descriptions:
            db.session.add(Work(description=desc, repair=repair))

        for name, qty in valid_expenses:
            db.session.add(ExpenseItem(name=name, quantity=float(qty), repair=repair))

        db.session.commit()
        flash('Ремонт добавлен!')
        return redirect(url_for('my_repairs' if current_user.role == 'worker' else 'admin_report'))

    return render_template('add_repair.html', workers=workers, scheduled_date=prefill_date)


@app.route('/edit_repair/<int:id>', methods=['GET', 'POST'])
@login_required
def edit_repair(id):
    repair = Repair.query.options(db.joinedload(Repair.workers)).get_or_404(id)

    # === Проверка доступа ===
    workers_list = list(repair.workers)
    if current_user.role == 'admin':
        pass  # админ — всегда имеет доступ
    elif current_user.role == 'worker':
        if current_user in repair.workers or len(workers_list) == 0:
            pass  # мастер участвует или ремонт свободный
        else:
            flash('Нет доступа к этому ремонту')
            return redirect(url_for('my_repairs'))
    else:
        flash('Нет доступа')
        return redirect(url_for('login'))

    # Список мастеров для выбора (кроме текущего, если не админ)
    if current_user.role == 'admin':
        workers = User.query.filter_by(role='worker').all()
    else:
        workers = User.query.filter(User.id != current_user.id, User.role == 'worker').all()

    if request.method == 'POST':
        # === Получение данных из формы ===
        car_brand = request.form.get('car_brand', '').strip()
        mileage_str = request.form.get('mileage', '').strip()
        work_descriptions = [desc.strip() for desc in request.form.getlist('work_description[]') if desc.strip()]
        expense_names = [name.strip() for name in request.form.getlist('expense_name[]')]
        expense_qtys = request.form.getlist('expense_qty[]')
        second_worker_id = request.form.get('second_worker')
        recommendations = request.form.get('recommendations', '').strip()
        scheduled_date = request.form.get('scheduled_date', '').strip()
        scheduled_time = request.form.get('scheduled_time', '').strip() or None

        # === Валидация обязательных полей ===
        if not car_brand:
            flash('Марка машины обязательна!')
            return render_template('add_repair.html',
                repair=repair, workers=workers,
                car_brand=car_brand,
                mileage=mileage_str,
                work_descriptions=work_descriptions,
                expense_names=expense_names,
                expense_qtys=expense_qtys,
                second_worker_id=second_worker_id,
                recommendations=recommendations,
                scheduled_date=scheduled_date
            )

        # === Обработка пробега ===
        try:
            mileage = int(mileage_str) if mileage_str else None
        except ValueError:
            flash('Пробег должен быть целым числом!')
            return render_template('add_repair.html',
                repair=repair, workers=workers,
                car_brand=car_brand,
                mileage=mileage_str,
                work_descriptions=work_descriptions,
                expense_names=expense_names,
                expense_qtys=expense_qtys,
                second_worker_id=second_worker_id,
                recommendations=recommendations,
                scheduled_date=scheduled_date
            )

        # === Валидация расходников ===
        valid_expenses = []
        max_len = max(len(expense_names), len(expense_qtys))
        for i in range(max_len):
            name = expense_names[i].strip() if i < len(expense_names) else ''
            qty = expense_qtys[i].strip() if i < len(expense_qtys) else ''

            if not name and not qty:
                continue  # пропускаем пустые строки

            if name and not qty:
                flash(f'Укажите количество для расходника "{name}"')
                return render_template('add_repair.html',
                    repair=repair, workers=workers,
                    car_brand=car_brand,
                    mileage=mileage_str,
                    work_descriptions=work_descriptions,
                    expense_names=expense_names,
                    expense_qtys=expense_qtys,
                    second_worker_id=second_worker_id,
                    recommendations=recommendations,
                    scheduled_date=scheduled_date
                )

            if qty and not name:
                flash('Укажите наименование расходника')
                return render_template('add_repair.html',
                    repair=repair, workers=workers,
                    car_brand=car_brand,
                    mileage=mileage_str,
                    work_descriptions=work_descriptions,
                    expense_names=expense_names,
                    expense_qtys=expense_qtys,
                    second_worker_id=second_worker_id,
                    recommendations=recommendations,
                    scheduled_date=scheduled_date
                )

            try:
                qty_float = float(qty)
                if qty_float <= 0:
                    raise ValueError()
            except ValueError:
                flash(f'Некорректное количество для "{name}" (должно быть положительным числом)')
                return render_template('add_repair.html',
                    repair=repair, workers=workers,
                    car_brand=car_brand,
                    mileage=mileage_str,
                    work_descriptions=work_descriptions,
                    expense_names=expense_names,
                    expense_qtys=expense_qtys,
                    second_worker_id=second_worker_id,
                    recommendations=recommendations,
                    scheduled_date=scheduled_date
                )
            valid_expenses.append((name, qty_float))

        # === Обновление даты (только для админа) ===
        if current_user.role == 'admin':
            if not scheduled_date:
                scheduled_date = date.today().strftime('%Y-%m-%d')
            repair.date = scheduled_date
            repair.scheduled_date = scheduled_date

        # === Обновление основных полей ===
        repair.car_brand = car_brand
        repair.mileage = mileage
        repair.recommendations = recommendations or None

        # === Обновление мастеров ===
        if current_user.role == 'admin':
            # Админ: если выбран мастер — назначить его; иначе — очистить
            repair.workers.clear()
            if second_worker_id:
                try:
                    worker = User.query.get(int(second_worker_id))
                    if worker and worker.role == 'worker':
                        repair.workers.append(worker)
                except (ValueError, TypeError):
                    pass
        else:
            # Мастер: добавить себя (если ещё не добавлен)
            if current_user not in repair.workers:
                repair.workers.append(current_user)
            # Добавить второго мастера, если выбран и валиден
            if second_worker_id:
                try:
                    second_worker = User.query.get(int(second_worker_id))
                    if (second_worker and 
                        second_worker.role == 'worker' and 
                        second_worker != current_user and
                        second_worker not in repair.workers):
                        repair.workers.append(second_worker)
                except (ValueError, TypeError):
                    pass

        # === Обновление работ и расходников ===
        Work.query.filter_by(repair_id=repair.id).delete()
        ExpenseItem.query.filter_by(repair_id=repair.id).delete()

        for desc in work_descriptions:
            db.session.add(Work(description=desc, repair=repair))
        for name, qty in valid_expenses:
            db.session.add(ExpenseItem(name=name, quantity=qty, repair=repair))

        # === Сохранение ===
        db.session.commit()
        flash('Ремонт успешно обновлён!')
        return redirect(url_for('my_repairs' if current_user.role == 'worker' else 'admin_report'))

    # === GET: подготовка данных для формы ===
    other_worker = None
    workers_list = list(repair.workers)

    if workers_list:
        if current_user.role == 'admin':
            other_worker = workers_list[0]  # первый мастер
        else:
            # найти мастера, отличного от текущего
            for w in workers_list:
                if w.id != current_user.id:
                    other_worker = w
                    break

    return render_template('add_repair.html',
        repair=repair,
        workers=workers,
        other_worker=other_worker,
        scheduled_date=repair.scheduled_date
    )

@app.route('/delete_repair/<int:id>')
@login_required
def delete_repair(id):
    repair = Repair.query.get_or_404(id)

    # Админ — всегда имеет доступ
    if current_user.role == 'admin':
        pass  # разрешено
    # Мастер — имеет доступ, если он в ремонте ИЛИ ремонт без мастеров
    elif current_user.role == 'worker':
        if current_user in repair.workers:
            pass  # уже участвует — ок
        elif len(repair.workers) == 0:
            pass  # свободный ремонт — можно удалять
        else:
            flash('Нет доступа')
            return redirect(url_for('my_repairs'))
    else:
        flash('Нет доступа')
        return redirect(url_for('login'))

    # Удаление происходит ТОЛЬКО если доступ разрешён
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
    repair.date = date.today().strftime('%Y-%m-%d')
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
        share = (r.amount * 0.5) / len(workers_in_repair)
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
    
    view = request.args.get('view', 'active')  # 'active' = в работе + завершённые
    if view not in ['active', 'upcoming']:
        view = 'active'

    today = datetime.today().date()

    if view == 'upcoming':
        # Предстоящие: scheduled_date > завтра
        query = Repair.query.filter(
            Repair.status == 'in_progress',
            Repair.scheduled_date > today.strftime('%Y-%m-%d')
        ).order_by(Repair.scheduled_date.asc())
    else:
        # Активные: всё как раньше, но с фильтрацией по дате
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

        query = query.order_by(Repair.amount.asc(), Repair.date.desc())

        if status_filter == 'in_progress':
            query = query.filter(Repair.status == 'in_progress')
        elif status_filter == 'completed':
            query = query.filter(Repair.status == 'completed')

        if master_id != 'all':
            query = query.join(repair_workers).filter(repair_workers.c.user_id == int(master_id))

    repairs = query.all()

    # Расчёт доходов (остаётся как есть, но только для active)
    income = {}
    if view != 'upcoming':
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
        view=view,
        status_filter=request.args.get('status', 'all'),
        master_id=request.args.get('master', 'all'),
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

    query = query.order_by(Repair.amount.asc(), Repair.date.desc())

    repairs = query.all()

    # === НОВАЯ ЛОГИКА: 50% админу, 50% мастерам ===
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
    	if r.amount <= 0:
        	continue
    	workers = [w for w in r.workers if w.role == 'worker']
    	if workers:
        	worker_total_share = r.amount * 0.5
        	per_worker = worker_total_share / len(workers)
        	total_income += per_worker  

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

@app.route('/admin/calendar')
@login_required
def admin_calendar():
    if current_user.role != 'admin':
        return redirect(url_for('my_repairs'))
    selected_date = request.args.get('date')
    repairs_on_date = []
    if selected_date:
        try:
            # Валидация формата даты
            datetime.strptime(selected_date, '%Y-%m-%d')
            repairs_on_date = Repair.query.filter_by(scheduled_date=selected_date).order_by(Repair.scheduled_time.asc()).all()
        except ValueError:
            selected_date = None
    return render_template('admin_calendar.html', selected_date=selected_date, repairs=repairs_on_date)

# === Смена пароля мастера (только для админа) ===
@app.route('/master/<int:master_id>/change_password', methods=['GET', 'POST'])
@login_required
def change_master_password(master_id):
    if current_user.role != 'admin':
        flash('Только администратор может менять пароли', 'error')
        return redirect(url_for('masters_list'))  # ← Обратите внимание: masters_list
    
    master = User.query.get_or_404(master_id)
    if master.role != 'worker':
        flash('Можно менять пароль только у мастеров', 'error')
        return redirect(url_for('masters_list'))
    
    if request.method == 'POST':
        new_password = request.form.get('new_password')
        confirm_password = request.form.get('confirm_password')
        
        if not new_password or len(new_password) < 4:
            flash('Пароль должен быть минимум 4 символа', 'error')
        elif new_password != confirm_password:
            flash('Пароли не совпадают', 'error')
        else:
            master.password = generate_password_hash(new_password)
            db.session.commit()
            flash(f'Пароль для {master.username} успешно изменён', 'success')
            return redirect(url_for('masters_list'))
    
    return render_template('change_password.html', master=master)



if __name__ == '__main__':
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False)
