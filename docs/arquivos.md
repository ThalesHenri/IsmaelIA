## Passenger.py
{
    #!/home1/thale132/rksistema/.venv/bin/python
    import os
    import sys

    PROJECT_ROOT = '/home1/thale132/rksistema/'
    sys.path.insert(0, PROJECT_ROOT)
    sys.path.insert(1, os.path.join(PROJECT_ROOT, 'restApi'))

    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'restApi.settings')

    from django.core.wsgi import get_wsgi_application
    from wsgiref.handlers import CGIHandler

    def application(environ, start_response):
        if 'PATH_INFO' not in environ or not environ['PATH_INFO']:
            environ['PATH_INFO'] = environ.get('REQUEST_URI', '/').split('?')[0]
        
        _app = get_wsgi_application()
        return _app(environ, start_response)

    if __name__ == '__main__':
        CGIHandler().run(application)


}

## .htaccess
{
    # 1. Dizemos ao Apache que arquivos .py são executáveis
    Options +ExecCGI
    AddHandler cgi-script .py
    DirectoryIndex passenger_wsgi.py

    RewriteEngine On

    # 2. Se for um arquivo real (CSS/JS/Imagem), entrega direto
    RewriteCond %{REQUEST_FILENAME} !-f
    RewriteCond %{REQUEST_FILENAME} !-d
    RewriteRule ^(.*)$ passenger_wsgi.py/$1 [QSA,L]

    # php -- BEGIN cPanel-generated handler, do not edit
    # Este domínio herda o pacote “PHP”.
    # php -- END cPanel-generated handler, do not edit
}
