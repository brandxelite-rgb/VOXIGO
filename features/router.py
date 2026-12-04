"""Routes for independently deployable live feature adapters."""
from . import voice, workspace, connectors, billing, notifications, razorpay, models, coding, entitlements, skills_center, photo_tools, video_tools

MODS=(voice,workspace,connectors,billing,notifications,razorpay,models,coding,entitlements,skills_center,photo_tools,video_tools)
def init(store):
    for module in MODS:module.init(store)

def dispatch(handler,store,method,path):
    if method=='POST' and path in {'/api/full/models/generate','/api/full/coding','/api/full/coding/propose','/api/full/workspace','/api/full/workspace/upload','/api/full/voice/callback'}:
        entitlements.check(store,handler.auth(True)['tenant'])
    if path.startswith('/api/full/razorpay') or path=='/hooks/full/billing/razorpay':
        return razorpay.route(handler,store,method,path)
    if path.startswith('/api/full/models'):
        return models.route(handler,store,method,path)
    if path.startswith('/api/full/coding'):
        return coding.route(handler,store,method,path)
    if method=='POST' and path in {'/api/full/photo/upload','/api/full/photo/jobs','/api/full/video'}:
        entitlements.check(store,handler.auth(True)['tenant'])
    if path.startswith('/api/full/photo'):
        return photo_tools.route(handler,store,method,path)
    if path.startswith('/api/full/video'):
        return video_tools.route(handler,store,method,path)
    if path.startswith('/api/full/skills'):
        return skills_center.route(handler,store,method,path)
    if path=='/api/full/entitlements':
        return entitlements.route(handler,store,method,path)
    if path.startswith(('/api/full/voice','/hooks/full/voice/')):
        return voice.route(handler,store,method,path)
    if path.startswith('/api/full/workspace'):
        return workspace.route(handler,store,method,path)
    if path.startswith('/api/full/connectors'):
        return connectors.route(handler,store,method,path)
    if path.startswith(('/api/full/billing','/hooks/full/billing/')):
        return billing.route(handler,store,method,path)
    if path.startswith('/api/full/notifications'):
        return notifications.route(handler,store,method,path)
    return False

def tick(store):
    return notifications.tick(store)
