# Brainbox LLM API - Ubuntu Linux Deployment Guide

This document provides step-by-step instructions for deploying the Brainbox LLM API on Ubuntu Linux servers with proper logging, background service management, and production-ready configuration.

## 📋 Prerequisites

- Ubuntu 20.04 LTS or newer
- Python 3.8+ (Python 3.9+ recommended)
- Minimum 4GB RAM, 20GB disk space
- Network access to Azure services
- sudo privileges

## 🛠️ System Setup

### 1. Update System Packages

```bash
sudo apt update && sudo apt upgrade -y
```

### 2. Install System Dependencies

```bash
# Install Python and development tools
sudo apt install -y python3 python3-pip python3-venv python3-dev

# Install system utilities
sudo apt install -y git curl wget nginx supervisor htop

# Install build essentials for Python packages
sudo apt install -y build-essential libssl-dev libffi-dev

# Install SQLite (if not already installed)
sudo apt install -y sqlite3 libsqlite3-dev
```

### 3. Create Application User

```bash
# Create dedicated user for the application
sudo useradd -m -s /bin/bash brainbox
sudo usermod -aG sudo brainbox

# Switch to application user
sudo su - brainbox
```

## 📁 Application Deployment

### 1. Clone Repository

```bash
# Create application directory
mkdir -p /home/brainbox/apps
cd /home/brainbox/apps

# Clone your repository (replace with your actual repo)
git clone <your-repository-url> brainbox-llm-api
cd brainbox-llm-api

# Or upload your files manually
# scp -r /path/to/local/brainbox-llm-api user@server:/home/brainbox/apps/
```

### 2. Create Python Virtual Environment

```bash
# Create virtual environment
python3 -m venv venv

# Activate virtual environment
source venv/bin/activate

# Upgrade pip
pip install --upgrade pip
```

### 3. Install Python Dependencies

```bash
# Install application dependencies
pip install -r requirements.txt

# Install additional production dependencies
pip install gunicorn supervisor
```

### 4. Create Environment Configuration

```bash
# Create environment file
nano .env
```

Add your environment variables:

```env
# Azure OpenAI Configuration
AZURE_OPENAI_ENDPOINT=https://your-openai-resource.openai.azure.com/
AZURE_OPENAI_API_KEY=your-api-key-here
AZURE_OPENAI_CHAT_API_VERSION=2024-10-21
AZURE_OPENAI_EMBEDDING_API_VERSION=2024-12-01-preview
AZURE_OPENAI_CHAT_MODEL=gpt-4.1
AZURE_OPENAI_EMBEDDING_MODEL=text-embedding-3-small

# Azure Blob Storage Configuration
AZURE_STORAGE_CONNECTION_STRING=your-storage-connection-string
AZURE_STORAGE_ACCOUNT_NAME=your-storage-account
AZURE_STORAGE_ACCOUNT_KEY=your-storage-key

# Database and Storage Paths
CHROMA_DB_PATH=/home/brainbox/data/chroma_db
LOCAL_DOCS_FOLDER=/home/brainbox/data/docs
CONVERSATION_DB_PATH=/home/brainbox/data/conversation_history.db

# Processing Configuration
CHUNK_SIZE=1000
CHUNK_OVERLAP=200
CONVERSATION_HISTORY_LIMIT=10

# Production Settings
LOG_LEVEL=INFO
MAX_WORKERS=4
```

### 5. Create Data Directories

```bash
# Create data directories
mkdir -p /home/brainbox/data/chroma_db
mkdir -p /home/brainbox/data/docs
mkdir -p /home/brainbox/logs

# Set permissions
chmod 755 /home/brainbox/data
chmod 755 /home/brainbox/logs
```

## 🔧 Logging Configuration

### 1. Create Logging Configuration File

```bash
nano /home/brainbox/apps/brainbox-llm-api/logging_config.py
```

Add the following logging configuration:

```python
import logging
import logging.handlers
import os
from datetime import datetime

def setup_logging():
    """Setup comprehensive logging configuration"""
    
    # Create logs directory if it doesn't exist
    log_dir = "/home/brainbox/logs"
    os.makedirs(log_dir, exist_ok=True)
    
    # Configure root logger
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S'
    )
    
    # Create formatters
    detailed_formatter = logging.Formatter(
        '%(asctime)s - %(name)s - %(levelname)s - %(filename)s:%(lineno)d - %(message)s'
    )
    
    simple_formatter = logging.Formatter(
        '%(asctime)s - %(levelname)s - %(message)s'
    )
    
    # Get root logger
    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)
    
    # Clear existing handlers
    root_logger.handlers.clear()
    
    # Console handler
    console_handler = logging.StreamHandler()
    console_handler.setLevel(logging.INFO)
    console_handler.setFormatter(simple_formatter)
    root_logger.addHandler(console_handler)
    
    # Application log file handler (rotating)
    app_handler = logging.handlers.RotatingFileHandler(
        filename=f"{log_dir}/brainbox_api.log",
        maxBytes=50*1024*1024,  # 50MB
        backupCount=10,
        encoding='utf-8'
    )
    app_handler.setLevel(logging.INFO)
    app_handler.setFormatter(detailed_formatter)
    root_logger.addHandler(app_handler)
    
    # Error log file handler
    error_handler = logging.handlers.RotatingFileHandler(
        filename=f"{log_dir}/brainbox_errors.log",
        maxBytes=20*1024*1024,  # 20MB
        backupCount=5,
        encoding='utf-8'
    )
    error_handler.setLevel(logging.ERROR)
    error_handler.setFormatter(detailed_formatter)
    root_logger.addHandler(error_handler)
    
    # Access log handler for API requests
    access_handler = logging.handlers.RotatingFileHandler(
        filename=f"{log_dir}/brainbox_access.log",
        maxBytes=30*1024*1024,  # 30MB
        backupCount=7,
        encoding='utf-8'
    )
    access_handler.setLevel(logging.INFO)
    access_handler.setFormatter(logging.Formatter(
        '%(asctime)s - %(message)s'
    ))
    
    # Create access logger
    access_logger = logging.getLogger("access")
    access_logger.addHandler(access_handler)
    access_logger.setLevel(logging.INFO)
    access_logger.propagate = False
    
    return root_logger, access_logger

# Initialize logging when module is imported
setup_logging()
```

### 2. Update Main Application File

```bash
nano /home/brainbox/apps/brainbox-llm-api/main.py
```

Add logging imports at the top of your main.py:

```python
import os
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from typing import List, Dict, Any, Optional, Iterator
import chromadb
import logging
import json
import time
from services.blob_storage_client import BlobStorageClient
from services.azure_openai_client import AzureOpenAIClient
from services.document_processor import DocumentProcessor
from services.conversation_history import ConversationHistory

# Import logging configuration
from logging_config import setup_logging

# Set up logger
logger = logging.getLogger(__name__)
access_logger = logging.getLogger("access")

app = FastAPI()

# Add middleware for access logging
@app.middleware("http")
async def log_requests(request: Request, call_next):
    start_time = time.time()
    
    # Log request
    access_logger.info(
        f"Request: {request.method} {request.url} - "
        f"Client: {request.client.host if request.client else 'unknown'} - "
        f"User-Agent: {request.headers.get('user-agent', 'unknown')}"
    )
    
    response = await call_next(request)
    
    # Calculate processing time
    process_time = time.time() - start_time
    
    # Log response
    access_logger.info(
        f"Response: {request.method} {request.url} - "
        f"Status: {response.status_code} - "
        f"Time: {process_time:.3f}s"
    )
    
    return response
```

## 🚀 Service Configuration

### 1. Create Gunicorn Configuration

```bash
nano /home/brainbox/apps/brainbox-llm-api/gunicorn.conf.py
```

Add the following configuration:

```python
# Gunicorn configuration file
import multiprocessing
import os

# Server socket
bind = "127.0.0.1:8000"
backlog = 2048

# Worker processes
workers = multiprocessing.cpu_count() * 2 + 1
worker_class = "uvicorn.workers.UvicornWorker"
worker_connections = 1000
max_requests = 1000
max_requests_jitter = 50

# Timeout settings
timeout = 120
keepalive = 2
graceful_timeout = 30

# Logging
access_log_format = '%(h)s %(l)s %(u)s %(t)s "%(r)s" %(s)s %(b)s "%(f)s" "%(a)s" %(D)s'
accesslog = "/home/brainbox/logs/gunicorn_access.log"
errorlog = "/home/brainbox/logs/gunicorn_error.log"
loglevel = "info"

# Process naming
proc_name = "brainbox-llm-api"

# Server mechanics
daemon = False
pidfile = "/home/brainbox/logs/brainbox-api.pid"
user = "brainbox"
group = "brainbox"
tmp_upload_dir = None

# Application
pythonpath = "/home/brainbox/apps/brainbox-llm-api"
chdir = "/home/brainbox/apps/brainbox-llm-api"

# SSL (if needed)
# keyfile = "/path/to/keyfile"
# certfile = "/path/to/certfile"

def when_ready(server):
    server.log.info("Brainbox LLM API server is ready. Listening on: %s", server.address)

def on_exit(server):
    server.log.info("Brainbox LLM API server is shutting down.")

def worker_int(worker):
    worker.log.info("Worker received INT or QUIT signal")

def pre_fork(server, worker):
    server.log.info("Worker spawned (pid: %s)", worker.pid)

def post_fork(server, worker):
    server.log.info("Worker spawned (pid: %s)", worker.pid)
```

### 2. Create Systemd Service

```bash
sudo nano /etc/systemd/system/brainbox-llm-api.service
```

Add the following service configuration:

```ini
[Unit]
Description=Brainbox LLM API Service
After=network.target
Wants=network.target

[Service]
Type=exec
User=brainbox
Group=brainbox
WorkingDirectory=/home/brainbox/apps/brainbox-llm-api
Environment=PATH=/home/brainbox/apps/brainbox-llm-api/venv/bin
ExecStart=/home/brainbox/apps/brainbox-llm-api/venv/bin/gunicorn main:app -c gunicorn.conf.py
ExecReload=/bin/kill -s HUP $MAINPID
Restart=always
RestartSec=10
StandardOutput=journal
StandardError=journal
SyslogIdentifier=brainbox-llm-api

# Resource limits
LimitNOFILE=65536
LimitNPROC=4096

# Security settings
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths=/home/brainbox/data /home/brainbox/logs

[Install]
WantedBy=multi-user.target
```

### 3. Enable and Start Service

```bash
# Reload systemd configuration
sudo systemctl daemon-reload

# Enable service to start on boot
sudo systemctl enable brainbox-llm-api

# Start the service
sudo systemctl start brainbox-llm-api

# Check service status
sudo systemctl status brainbox-llm-api
```

## 🌐 Reverse Proxy Configuration (Nginx)

### 1. Create Nginx Configuration

```bash
sudo nano /etc/nginx/sites-available/brainbox-llm-api
```

Add the following configuration:

```nginx
server {
    listen 80;
    server_name your-domain.com;  # Replace with your domain
    client_max_body_size 100M;
    
    # Security headers
    add_header X-Frame-Options "SAMEORIGIN" always;
    add_header X-XSS-Protection "1; mode=block" always;
    add_header X-Content-Type-Options "nosniff" always;
    add_header Referrer-Policy "no-referrer-when-downgrade" always;
    add_header Content-Security-Policy "default-src 'self' http: https: data: blob: 'unsafe-inline'" always;
    
    # API endpoints
    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        
        # Timeout settings
        proxy_connect_timeout 60s;
        proxy_send_timeout 60s;
        proxy_read_timeout 300s;
        
        # Buffer settings
        proxy_buffering off;
        proxy_request_buffering off;
    }
    
    # Streaming endpoints
    location /query/stream {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        
        # SSE specific settings
        proxy_buffering off;
        proxy_cache off;
        proxy_set_header Connection '';
        proxy_http_version 1.1;
        chunked_transfer_encoding off;
        
        # Timeout settings for streaming
        proxy_connect_timeout 60s;
        proxy_send_timeout 300s;
        proxy_read_timeout 300s;
    }
    
    # Health check endpoint
    location /health {
        proxy_pass http://127.0.0.1:8000;
        access_log off;
    }
    
    # Access logs
    access_log /var/log/nginx/brainbox-api-access.log;
    error_log /var/log/nginx/brainbox-api-error.log;
}
```

### 2. Enable Nginx Site

```bash
# Enable the site
sudo ln -s /etc/nginx/sites-available/brainbox-llm-api /etc/nginx/sites-enabled/

# Test nginx configuration
sudo nginx -t

# Restart nginx
sudo systemctl restart nginx
```

## 📊 Log Management

### 1. Create Log Rotation Configuration

```bash
sudo nano /etc/logrotate.d/brainbox-llm-api
```

Add the following configuration:

```
/home/brainbox/logs/*.log {
    daily
    missingok
    rotate 30
    compress
    delaycompress
    notifempty
    create 644 brainbox brainbox
    postrotate
        systemctl reload brainbox-llm-api > /dev/null 2>&1 || true
    endscript
}

/var/log/nginx/brainbox-api-*.log {
    daily
    missingok
    rotate 30
    compress
    delaycompress
    notifempty
    create 644 www-data www-data
    postrotate
        systemctl reload nginx > /dev/null 2>&1 || true
    endscript
}
```

### 2. Log Monitoring Script

```bash
nano /home/brainbox/scripts/monitor_logs.sh
```

Create a monitoring script:

```bash
#!/bin/bash

# Log monitoring script for Brainbox LLM API
LOG_DIR="/home/brainbox/logs"
ALERT_EMAIL="admin@yourcompany.com"  # Replace with your email

# Function to check log file size
check_log_size() {
    local file=$1
    local max_size_mb=$2
    
    if [[ -f "$file" ]]; then
        local size_mb=$(du -m "$file" | cut -f1)
        if [[ $size_mb -gt $max_size_mb ]]; then
            echo "WARNING: Log file $file is ${size_mb}MB (exceeds ${max_size_mb}MB limit)"
        fi
    fi
}

# Function to check for errors in logs
check_errors() {
    local logfile=$1
    local error_count=$(grep -c "ERROR\|CRITICAL" "$logfile" 2>/dev/null || echo 0)
    
    if [[ $error_count -gt 10 ]]; then
        echo "WARNING: Found $error_count errors in $logfile"
    fi
}

# Function to check service status
check_service() {
    if ! systemctl is-active --quiet brainbox-llm-api; then
        echo "CRITICAL: Brainbox LLM API service is not running!"
        return 1
    fi
    return 0
}

# Main monitoring
echo "=== Brainbox LLM API Log Monitor - $(date) ==="

# Check service status
check_service

# Check log file sizes
check_log_size "$LOG_DIR/brainbox_api.log" 100
check_log_size "$LOG_DIR/brainbox_errors.log" 50
check_log_size "$LOG_DIR/brainbox_access.log" 200

# Check for recent errors
if [[ -f "$LOG_DIR/brainbox_errors.log" ]]; then
    check_errors "$LOG_DIR/brainbox_errors.log"
fi

# Check disk space
disk_usage=$(df /home/brainbox | awk 'NR==2 {print $5}' | sed 's/%//')
if [[ $disk_usage -gt 85 ]]; then
    echo "WARNING: Disk usage is at ${disk_usage}%"
fi

echo "=== Monitor completed ==="
```

Make the script executable:

```bash
chmod +x /home/brainbox/scripts/monitor_logs.sh
```

### 3. Setup Cron Jobs

```bash
# Edit crontab for brainbox user
crontab -e
```

Add the following cron jobs:

```bash
# Monitor logs every 30 minutes
*/30 * * * * /home/brainbox/scripts/monitor_logs.sh >> /home/brainbox/logs/monitor.log 2>&1

# Clean up old temporary files daily
0 2 * * * find /home/brainbox/data/docs -name "*.pdf" -mtime +1 -delete

# Check service health every 5 minutes
*/5 * * * * systemctl is-active --quiet brainbox-llm-api || systemctl restart brainbox-llm-api
```

## 🔍 Monitoring and Management

### 1. Service Management Commands

```bash
# Check service status
sudo systemctl status brainbox-llm-api

# View logs (real-time)
sudo journalctl -u brainbox-llm-api -f

# View application logs
tail -f /home/brainbox/logs/brainbox_api.log

# View error logs
tail -f /home/brainbox/logs/brainbox_errors.log

# View access logs
tail -f /home/brainbox/logs/brainbox_access.log

# Restart service
sudo systemctl restart brainbox-llm-api

# Stop service
sudo systemctl stop brainbox-llm-api

# Start service
sudo systemctl start brainbox-llm-api
```

### 2. Log Analysis Commands

```bash
# Count API requests in the last hour
grep "$(date +'%Y-%m-%d %H')" /home/brainbox/logs/brainbox_access.log | wc -l

# Find error patterns
grep -E "ERROR|CRITICAL" /home/brainbox/logs/brainbox_api.log | tail -20

# Monitor real-time API requests
tail -f /home/brainbox/logs/brainbox_access.log | grep "Request:"

# Check most accessed endpoints
grep "Request:" /home/brainbox/logs/brainbox_access.log | awk '{print $6}' | sort | uniq -c | sort -nr

# Monitor response times
grep "Time:" /home/brainbox/logs/brainbox_access.log | awk '{print $NF}' | sed 's/s$//' | sort -n
```

## 🔒 Security Configuration

### 1. Firewall Setup

```bash
# Enable UFW firewall
sudo ufw enable

# Allow SSH (adjust port if needed)
sudo ufw allow ssh

# Allow HTTP and HTTPS
sudo ufw allow 80
sudo ufw allow 443

# Check firewall status
sudo ufw status
```

### 2. SSL Certificate (Let's Encrypt)

```bash
# Install Certbot
sudo apt install certbot python3-certbot-nginx

# Obtain SSL certificate
sudo certbot --nginx -d your-domain.com

# Test automatic renewal
sudo certbot renew --dry-run
```

## 🚀 Performance Optimization

### 1. System Tuning

```bash
# Increase file descriptor limits
echo "* soft nofile 65536" | sudo tee -a /etc/security/limits.conf
echo "* hard nofile 65536" | sudo tee -a /etc/security/limits.conf

# Configure kernel parameters for high-performance networking
echo "net.core.somaxconn = 65535" | sudo tee -a /etc/sysctl.conf
echo "net.core.netdev_max_backlog = 5000" | sudo tee -a /etc/sysctl.conf

# Apply changes
sudo sysctl -p
```

### 2. Application Performance

```bash
# Monitor application performance
htop

# Check memory usage
free -h

# Check disk usage
df -h

# Monitor network connections
ss -tulpn | grep :8000
```

## 🆘 Troubleshooting

### Common Issues and Solutions

1. **Service won't start**
   ```bash
   # Check logs
   sudo journalctl -u brainbox-llm-api -n 50
   
   # Check configuration
   /home/brainbox/apps/brainbox-llm-api/venv/bin/python -m main
   ```

2. **High memory usage**
   ```bash
   # Monitor memory
   ps aux | grep gunicorn
   
   # Restart service
   sudo systemctl restart brainbox-llm-api
   ```

3. **Database issues**
   ```bash
   # Check database permissions
   ls -la /home/brainbox/data/
   
   # Reset database
   rm /home/brainbox/data/conversation_history.db
   sudo systemctl restart brainbox-llm-api
   ```

4. **Azure connectivity issues**
   ```bash
   # Test Azure OpenAI connectivity
   curl -H "api-key: YOUR_API_KEY" "https://your-endpoint.openai.azure.com/openai/deployments/gpt-4/chat/completions?api-version=2024-10-21"
   ```

## 📋 Deployment Checklist

- [ ] Ubuntu system updated and configured
- [ ] Application user created
- [ ] Python virtual environment set up
- [ ] Dependencies installed
- [ ] Environment variables configured
- [ ] Data directories created with proper permissions
- [ ] Logging configuration implemented
- [ ] Systemd service created and enabled
- [ ] Nginx reverse proxy configured
- [ ] SSL certificate installed (if applicable)
- [ ] Firewall configured
- [ ] Log rotation set up
- [ ] Monitoring scripts configured
- [ ] Cron jobs scheduled
- [ ] Service tested and running
- [ ] Health check endpoint accessible
- [ ] All endpoints tested
- [ ] Performance monitoring active

## 📞 Maintenance

### Regular Maintenance Tasks

1. **Weekly**
   - Check log file sizes
   - Review error logs
   - Monitor disk space
   - Check service status

2. **Monthly**
   - Update system packages
   - Review security logs
   - Clean up old log files
   - Performance optimization review

3. **Quarterly**
   - Security audit
   - Backup configuration files
   - Review and update documentation
   - Capacity planning review

Your Brainbox LLM API is now deployed and running as a production service on Ubuntu Linux with comprehensive logging and monitoring!
