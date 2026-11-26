# HorseManagement
A program to manage Horses

Before using the WEB UI, the CLI needs to be ran once to create users and passwords. And it is used to add users 

The Program has the option to send an email to you, when certain actions are due, like a reminder that a horse needs to see the farrier. 
I use a cron  to have that run automatically 

On Linux, use a private config file for the SMTP settings. Cron won’t automatically inherit variables from your terminal.

1. Create the file:

```bash
mkdir -p ~/.config/horse_management
chmod 700 ~/.config/horse_management
nano ~/.config/horse_management/email.env
```

Add these lines, using a **Google App Password** for `SMTP_PASSWORD` (not your Google account password). Remove any spaces from the app password:

```sh
SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_FROM=your.name@gmail.com
SMTP_TO=any.recipient@gmail.com
SMTP_USERNAME=user.name@gmail.com
SMTP_PASSWORD='your-app-password'
```

Save, then restrict access to the file:

```bash
chmod 600 ~/.config/horse_management/email.env
```

2. Add the daily 8:00 AM schedule with `crontab -e`:

```cron
0 8 * * * set -a && . "$HOME/.config/horse_management/email.env" && set +a && cd /home/dennis/Desktop/Python/Lessons/Projects && /usr/bin/python3 horse_management.py --send-farrier-reminders >> /home/dennis/Desktop/Python/Lessons/Projects/farrier_reminders.log 2>&1
```

Save the crontab, then check it with `crontab -l`. The job runs `horse_management.py` daily and sends an email only when a horse’s farrier date is exactly one week away.
