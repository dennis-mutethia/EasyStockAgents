FROM python:3.13-slim-bullseye
WORKDIR /app
COPY requirements.txt .
RUN pip install --upgrade pip && pip install -r requirements.txt
RUN ln -sf /usr/share/zoneinfo/Africa/Nairobi /etc/localtime
COPY . .
EXPOSE 5001
CMD ["python", "app.py"]
