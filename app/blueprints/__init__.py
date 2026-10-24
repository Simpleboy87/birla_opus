def register_blueprints(app):
    from . import admin, assistant, auth, main, reports, stock
    for m in (auth, main, stock, admin, assistant, reports):
        app.register_blueprint(m.bp)
