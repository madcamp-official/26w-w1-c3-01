from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from .routers import items

app = FastAPI(title="스터디 모임")
app.include_router(items.router, prefix="/api")


@app.get("/", response_class=HTMLResponse)
def home():
    return "<html><body><h1>스터디 모임</h1><a href='/about'>소개</a></body></html>"


@app.get("/about", response_class=HTMLResponse)
def about():
    return "<html><body><h1>소개</h1><p>함께 공부해요</p><a href='/'>홈</a></body></html>"
