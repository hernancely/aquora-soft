from django.shortcuts import render
from django.template.loader import render_to_string

OOB_CLOSE_MODAL = '<div id="modal" hx-swap-oob="true"></div>'
OOB_CLOSE_DRAWER = '<div id="drawer" hx-swap-oob="true"></div>'


def is_htmx(request):
    return request.headers.get('HX-Request') == 'true'


def oob_toast(message, tone='success'):
    return render_to_string('organisms/_toast_oob.html', {'message': message, 'tone': tone})


def modal_response(request, template, context=None):
    """Render a modal organism (which is itself a <div id="modal"> fragment) and force
    HTMX to swap it into #modal via outerHTML, no matter what hx-target/hx-swap the
    triggering element declared.

    Without this, a validation-error re-render of a create/edit modal -- submitted from
    a <form hx-target="#some-table" hx-swap="outerHTML"> -- lands inside the table's
    slot instead of #modal, while the original #modal is left stuck on screen with no
    working close handler: two overlapping, unclosable modals. Also covers the initial
    GET that opens a modal (buttons target #modal with the default innerHTML swap),
    which nests a duplicate id="modal" inside the empty shell <div id="modal"></div>.
    """
    response = render(request, template, context or {})
    response['HX-Retarget'] = '#modal'
    response['HX-Reswap'] = 'outerHTML'
    return response
