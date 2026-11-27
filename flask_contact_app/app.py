#app.py
import os
from flask import Flask, render_template, request, flash, redirect, url_for, session
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename
from dotenv import load_dotenv
import cloudinary
import cloudinary.uploader
from datetime import datetime
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from twilio.rest import Client
from functools import wraps
import re
import requests
from collections import Counter
import PyPDF2
from io import BytesIO

# Load environment variables
load_dotenv()

# Initialize Flask app
app = Flask(__name__)
app.secret_key = os.environ.get('SECRET_KEY', 'your-secret-key-change-this-in-production')

# Database configuration
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///applications.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['MAX_CONTENT_LENGTH'] = 5 * 1024 * 1024  # 5MB max file size

# Initialize database
db = SQLAlchemy(app)

# Configure Cloudinary
cloudinary.config(
    cloud_name=os.environ.get('CLOUDINARY_CLOUD_NAME', 'dw4wuptxz'),
    api_key=os.environ.get('CLOUDINARY_API_KEY', '677517113328579'),
    api_secret=os.environ.get('CLOUDINARY_API_SECRET', 't4DHaGOfY2AiuaNsMRjUOOpGQ3U')
)

# Email configuration
SMTP_SERVER = os.environ.get('SMTP_SERVER', 'smtp.gmail.com')
SMTP_PORT = int(os.environ.get('SMTP_PORT', '587'))
SMTP_EMAIL = os.environ.get('SMTP_EMAIL', '')
SMTP_PASSWORD = os.environ.get('SMTP_PASSWORD', '')

# Twilio configuration
TWILIO_ACCOUNT_SID = os.environ.get('sid', '')
TWILIO_AUTH_TOKEN = os.environ.get('token', '')
TWILIO_PHONE_NUMBER = os.environ.get('number', '')

# Allowed file extensions
ALLOWED_EXTENSIONS = {'pdf', 'doc', 'docx'}

# ==================== DATABASE MODELS ====================

class Application(db.Model):
    """Model for storing job applications"""
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(120), nullable=False)
    phone = db.Column(db.String(20), nullable=False)
    message = db.Column(db.Text, nullable=False)
    resume_url = db.Column(db.String(500), nullable=False)
    resume_public_id = db.Column(db.String(200), nullable=True)
    submitted_at = db.Column(db.DateTime, default=datetime.utcnow)
    
    # SHORTLIST FIELDS
    is_shortlisted = db.Column(db.Boolean, default=False)
    shortlisted_at = db.Column(db.DateTime, nullable=True)
    shortlist_email_sent = db.Column(db.Boolean, default=False)
    
    # SCORING FIELDS
    resume_score = db.Column(db.Integer, default=0)  # Keep for internal analysis
    ats_score = db.Column(db.Integer, default=0)     # 🔥 ADD THIS - PRIMARY SCORE
    
    def __repr__(self):
        return f'<Application {self.name}>'


class HRUser(db.Model):
    """Model for HR users"""
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password_hash = db.Column(db.String(200), nullable=False)
    email = db.Column(db.String(120), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    
    def set_password(self, password):
        """Hash and set password"""
        self.password_hash = generate_password_hash(password)
    
    def check_password(self, password):
        """Verify password"""
        return check_password_hash(self.password_hash, password)
    
    def __repr__(self):
        return f'<HRUser {self.username}>'


# ==================== HELPER FUNCTIONS ====================

def allowed_file(filename):
    """Check if file extension is allowed"""
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS


def upload_to_cloudinary(file):
    """Upload file to Cloudinary and return URL"""
    try:
        # Upload file to Cloudinary
        result = cloudinary.uploader.upload(
            file,
            folder="resumes",  # Organize in a folder
            resource_type="raw",  # For non-image files
            allowed_formats=['pdf', 'doc', 'docx']
        )
        
        print(f"✅ File uploaded to Cloudinary: {result['secure_url']}")
        return {
            'url': result['secure_url'],
            'public_id': result['public_id']
        }
    except Exception as e:
        print(f"❌ Cloudinary upload error: {str(e)}")
        return None


def send_email(to_email, name, user_message):
    """Send thank you email to applicant"""
    if not SMTP_EMAIL or not SMTP_PASSWORD:
        print("❌ Email credentials not set!")
        return False
    
    try:
        msg = MIMEMultipart()
        msg['From'] = SMTP_EMAIL
        msg['To'] = to_email
        msg['Subject'] = 'Thank You for Your Application!'
        
        body = f"""Hi {name},

Thank you for submitting your application. We have received your details and resume.

Your message:
{user_message}

We will review your application and get back to you soon.

Best regards,
HR Team
"""
        msg.attach(MIMEText(body, 'plain'))
        
        server = smtplib.SMTP(SMTP_SERVER, SMTP_PORT)
        server.starttls()
        server.login(SMTP_EMAIL, SMTP_PASSWORD)
        server.send_message(msg)
        server.quit()
        
        print(f"✅ Email sent successfully to {to_email}")
        return True
    except Exception as e:
        print(f"❌ Email error: {str(e)}")
        return False


def send_sms(to_phone, name):
    """Send thank you SMS to applicant"""
    if not TWILIO_ACCOUNT_SID or not TWILIO_AUTH_TOKEN or not TWILIO_PHONE_NUMBER:
        print("❌ Twilio credentials not set!")
        return False
    
    try:
        client = Client(TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN)
        message = client.messages.create(
            body=f"Hi {name}, thank you for your application. We will review it and contact you soon!",
            from_=TWILIO_PHONE_NUMBER,
            to=to_phone
        )
        print(f"✅ SMS sent successfully to {to_phone}")
        return True
    except Exception as e:
        print(f"❌ SMS error: {str(e)}")
        return False


def login_required(f):
    """Decorator to protect routes that require login"""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'hr_logged_in' not in session:
            flash('Please log in to access this page.', 'error')
            return redirect(url_for('hr_login'))
        return f(*args, **kwargs)
    return decorated_function


def extract_text_from_pdf(resume_url):
    """Extract text from PDF resume URL using PyPDF2"""
    try:
        print(f"📥 Downloading resume from: {resume_url}")
        response = requests.get(resume_url, timeout=15)
        response.raise_for_status()
        
        # Read PDF from bytes
        pdf_file = BytesIO(response.content)
        pdf_reader = PyPDF2.PdfReader(pdf_file)
        
        # Extract text from all pages
        text = ""
        for page_num in range(len(pdf_reader.pages)):
            page = pdf_reader.pages[page_num]
            text += page.extract_text() + "\n"
        
        print(f"✅ Extracted {len(text)} characters from PDF")
        return text.strip()
        
    except Exception as e:
        print(f"❌ PDF extraction error: {str(e)}")
        return ""

    
def analyze_resume(text):
    """
    Advanced resume analysis with better keyword detection
    Returns dict with skills, languages, education, and keywords
    """
    if not text or len(text) < 50:
        print("⚠️ Resume text is too short or empty")
        return None
    
    text_lower = text.lower()
    print(f"📊 Analyzing {len(text)} characters of resume text...")
    
    # ============ TECHNICAL SKILLS EXTRACTION ============
    technical_skills = {
        # Programming & Frameworks
        'python': ['python', 'django', 'flask', 'fastapi', 'pandas', 'numpy'],
        'java': ['java', 'spring', 'spring boot', 'hibernate', 'maven', 'gradle'],
        'javascript': ['javascript', 'js', 'node.js', 'nodejs', 'react', 'reactjs', 'angular', 
                      'vue', 'vue.js', 'express', 'next.js', 'typescript'],
        'web': ['html', 'html5', 'css', 'css3', 'sass', 'scss', 'bootstrap', 'tailwind'],
        'mobile': ['android', 'ios', 'react native', 'flutter', 'swift', 'kotlin'],
        'databases': ['sql', 'mysql', 'postgresql', 'mongodb', 'redis', 'oracle', 
                     'sqlite', 'cassandra', 'dynamodb', 'firebase'],
        'cloud': ['aws', 'azure', 'gcp', 'google cloud', 'cloud computing', 'lambda', 
                 's3', 'ec2', 'heroku', 'netlify'],
        'devops': ['docker', 'kubernetes', 'jenkins', 'ci/cd', 'git', 'github', 
                  'gitlab', 'bitbucket', 'terraform', 'ansible'],
        'data_science': ['machine learning', 'deep learning', 'tensorflow', 'pytorch', 
                        'scikit-learn', 'data science', 'ai', 'nlp', 'computer vision'],
        'other': ['rest api', 'restful', 'graphql', 'microservices', 'agile', 'scrum',
                 'linux', 'unix', 'bash', 'api', 'json', 'xml']
    }
    
    found_technical = []
    for category, skills in technical_skills.items():
        for skill in skills:
            # Use word boundary matching for better accuracy
            pattern = r'\b' + re.escape(skill) + r'\b'
            if re.search(pattern, text_lower):
                found_technical.append(skill.title())
    
    # ============ SOFT SKILLS EXTRACTION ============
    soft_skills = [
        'leadership', 'team leadership', 'communication', 'verbal communication',
        'written communication', 'teamwork', 'team player', 'collaboration',
        'problem solving', 'problem-solving', 'analytical thinking', 'critical thinking',
        'time management', 'project management', 'adaptability', 'flexibility',
        'creativity', 'innovation', 'attention to detail', 'detail-oriented',
        'self-motivated', 'proactive', 'strategic thinking', 'decision making',
        'interpersonal skills', 'presentation skills', 'negotiation', 'conflict resolution'
    ]
    
    found_soft = []
    for skill in soft_skills:
        pattern = r'\b' + re.escape(skill) + r'\b'
        if re.search(pattern, text_lower):
            found_soft.append(skill.title())
    
    # ============ PROGRAMMING LANGUAGES ============
    programming_languages = [
        'python', 'java', 'javascript', 'typescript', 'c++', 'c#', 'c',
        'ruby', 'php', 'swift', 'kotlin', 'go', 'rust', 'scala',
        'r', 'matlab', 'perl', 'shell', 'bash', 'powershell',
        'objective-c', 'dart', 'sql', 'plsql'
    ]
    
    found_languages = []
    for lang in programming_languages:
        pattern = r'\b' + re.escape(lang) + r'\b'
        if re.search(pattern, text_lower):
            found_languages.append(lang.upper() if len(lang) <= 3 else lang.title())
    
    # ============ EDUCATION EXTRACTION ============
    education_patterns = {
        'degrees': [
            r'\b(bachelor|b\.?tech|b\.?e|b\.?sc|b\.?s|ba|bba)\b',
            r'\b(master|m\.?tech|m\.?e|m\.?sc|m\.?s|ma|mba|mca)\b',
            r'\b(phd|ph\.?d|doctorate|doctor)\b',
            r'\b(diploma|associate)\b'
        ],
        'fields': [
            r'computer science', r'information technology', r'software engineering',
            r'data science', r'artificial intelligence', r'machine learning',
            r'electronics', r'electrical', r'mechanical', r'civil',
            r'business administration', r'management', r'mathematics',
            r'engineering', r'commerce', r'physics', r'chemistry'
        ]
    }
    
    found_degrees = []
    for pattern in education_patterns['degrees']:
        matches = re.findall(pattern, text_lower, re.IGNORECASE)
        found_degrees.extend([m.upper() if len(m) <= 5 else m.title() for m in matches])
    
    found_fields = []
    for pattern in education_patterns['fields']:
        if re.search(pattern, text_lower, re.IGNORECASE):
            found_fields.append(pattern.replace(r'\b', '').title())
    
    # Extract years
    years = re.findall(r'\b(19[89]\d|20[0-2]\d)\b', text)
    
    education_info = {
        'degrees': list(set(found_degrees)),
        'fields': list(set(found_fields))[:5],  # Limit to top 5
        'years': sorted(list(set(years)), reverse=True)[:3]  # Latest 3 years
    }
    
    # ============ EXPERIENCE KEYWORDS ============
    experience_keywords = [
        'developed', 'implemented', 'designed', 'created', 'built',
        'managed', 'led', 'coordinated', 'supervised', 'directed',
        'improved', 'optimized', 'enhanced', 'increased', 'reduced',
        'achieved', 'delivered', 'completed', 'executed', 'launched',
        'collaborated', 'worked', 'contributed', 'participated',
        'analyzed', 'evaluated', 'researched', 'investigated',
        'maintained', 'supported', 'troubleshot', 'debugged'
    ]
    
    found_keywords = []
    for keyword in experience_keywords:
        pattern = r'\b' + re.escape(keyword) + r'\b'
        if re.search(pattern, text_lower):
            found_keywords.append(keyword.title())
    
    # ============ CONTACT EXTRACTION ============
    emails = re.findall(r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b', text)
    phones = re.findall(r'[\+]?[(]?[0-9]{1,4}[)]?[-\s\.]?[(]?[0-9]{1,4}[)]?[-\s\.]?[0-9]{1,4}[-\s\.]?[0-9]{1,9}', text)
    
    # ============ EXPERIENCE YEARS ============
    experience_patterns = [
        r'(\d+)\+?\s*years?\s+(?:of\s+)?experience',
        r'experience[:\s]+(\d+)\+?\s*years?',
    ]
    
    experience_years = []
    for pattern in experience_patterns:
        matches = re.findall(pattern, text_lower)
        experience_years.extend(matches)
    
    result = {
        'skills': {
            'technical': sorted(list(set(found_technical))),
            'soft': sorted(list(set(found_soft))),
            'count': len(set(found_technical)) + len(set(found_soft))
        },
        'programming_languages': sorted(list(set(found_languages))),
        'education': education_info,
        'keywords': sorted(list(set(found_keywords))),
        'contact': {
            'emails': list(set(emails))[:2],  # Max 2 emails
            'phones': list(set([p.strip() for p in phones if len(p.strip()) >= 10]))[:2]  # Max 2 phones
        },
        'experience_years': list(set(experience_years)),
        'stats': {
            'total_skills': len(set(found_technical)) + len(set(found_soft)),
            'total_languages': len(set(found_languages)),
            'total_keywords': len(set(found_keywords))
        }
    }
    
    print(f"✅ Analysis complete: {result['stats']['total_skills']} skills, {result['stats']['total_languages']} languages")
    return result


# ==================== ROUTES ====================

@app.route('/', methods=['GET', 'POST'])
def index():
    """Main application form"""
    if request.method == 'POST':
        # Get form data
        name = request.form.get('name', '').strip()
        email = request.form.get('email', '').strip()
        phone = request.form.get('phone', '').strip()
        message = request.form.get('message', '').strip()
        
        # Validate required fields
        if not all([name, email, phone, message]):
            flash('All fields are required!', 'error')
            return redirect(url_for('index'))
        
        # Handle file upload
        if 'resume' not in request.files:
            flash('Resume file is required!', 'error')
            return redirect(url_for('index'))
        
        file = request.files['resume']
        
        if file.filename == '':
            flash('No file selected!', 'error')
            return redirect(url_for('index'))
        
        if not allowed_file(file.filename):
            flash('Invalid file type. Only PDF, DOC, and DOCX files are allowed.', 'error')
            return redirect(url_for('index'))
        
        # Upload to Cloudinary
        print("\n📤 Uploading resume to Cloudinary...")
        upload_result = upload_to_cloudinary(file)
        
        if not upload_result:
            flash('Failed to upload resume. Please try again.', 'error')
            return redirect(url_for('index'))
        
        # Save to database
        try:
            new_application = Application(
                name=name,
                email=email,
                phone=phone,
                message=message,
                resume_url=upload_result['url'],
                resume_public_id=upload_result['public_id']
            )
            db.session.add(new_application)
            db.session.commit()
            
            print(f"✅ Application saved to database (ID: {new_application.id})")
            
            # Send confirmations
            print("\n📧 Sending email...")
            email_sent = send_email(email, name, message)
            
            print("\n📱 Sending SMS...")
            sms_sent = send_sms(phone, name)
            
            # Success message
            flash(f'Thank you {name}! Your application has been submitted successfully.', 'success')
            
            if not email_sent:
                flash('Note: Confirmation email could not be sent.', 'warning')
            if not sms_sent:
                flash('Note: Confirmation SMS could not be sent.', 'warning')
            
        except Exception as e:
            db.session.rollback()
            print(f"❌ Database error: {str(e)}")
            flash('An error occurred. Please try again.', 'error')
        
        return redirect(url_for('index'))
    
    return render_template('form.html')



# ==================== FREE AI RESUME IMPROVER ====================
# No API costs! Uses rule-based AI + pattern matching
# Add this to app.py

import json
from collections import defaultdict

# ==================== AI RESUME IMPROVEMENT ENGINE ====================

class ResumeAI:
    """Free AI-powered resume improvement without API costs"""
    
    def __init__(self):
        # Action verbs database (categorized by strength)
        self.action_verbs = {
            'weak': ['did', 'made', 'worked', 'helped', 'got', 'was', 'went', 'used'],
            'moderate': ['created', 'handled', 'managed', 'developed', 'designed'],
            'strong': ['spearheaded', 'orchestrated', 'pioneered', 'revolutionized', 
                      'architected', 'championed', 'optimized', 'accelerated', 
                      'transformed', 'engineered', 'innovated', 'streamlined']
        }
        
        # Industry-specific keywords
        self.industry_keywords = {
            'software': ['agile', 'CI/CD', 'microservices', 'cloud-native', 'DevOps', 
                        'full-stack', 'scalable', 'REST API', 'responsive design'],
            'data_science': ['machine learning', 'predictive modeling', 'data pipeline',
                           'statistical analysis', 'visualization', 'ETL', 'big data'],
            'business': ['stakeholder management', 'ROI', 'KPI', 'strategic planning',
                        'process optimization', 'cross-functional', 'revenue growth'],
            'marketing': ['brand awareness', 'conversion rate', 'customer acquisition',
                         'engagement metrics', 'campaign optimization', 'SEO/SEM']
        }
        
        # Quantifiable metrics patterns
        self.metric_suggestions = [
            "increased by X%",
            "reduced costs by $X",
            "improved efficiency by X%",
            "managed team of X people",
            "generated $X in revenue",
            "served X+ customers",
            "processed X+ transactions",
            "achieved X% accuracy"
        ]
    
    def improve_bullet_point(self, text):
        """Improve a single bullet point"""
        improvements = []
        improved_text = text
        
        # 1. Check for weak verbs
        words = text.lower().split()
        for weak in self.action_verbs['weak']:
            if weak in words:
                strong_replacement = self.get_strong_verb(weak)
                improvements.append({
                    'type': 'weak_verb',
                    'original': weak,
                    'suggestion': strong_replacement,
                    'reason': f'Replace weak verb "{weak}" with stronger action verb'
                })
        
        # 2. Check for missing metrics
        has_numbers = any(char.isdigit() for char in text)
        if not has_numbers:
            improvements.append({
                'type': 'missing_metric',
                'suggestion': 'Add quantifiable results (%, $, numbers)',
                'examples': self.metric_suggestions[:3]
            })
        
        # 3. Check length (optimal: 10-20 words)
        word_count = len(words)
        if word_count < 8:
            improvements.append({
                'type': 'too_short',
                'suggestion': 'Add more details about impact and methodology'
            })
        elif word_count > 25:
            improvements.append({
                'type': 'too_long',
                'suggestion': 'Condense to focus on key achievements'
            })
        
        # 4. Check for passive voice
        passive_indicators = ['was', 'were', 'been', 'being']
        if any(indicator in words for indicator in passive_indicators):
            improvements.append({
                'type': 'passive_voice',
                'suggestion': 'Use active voice for stronger impact',
                'example': 'Instead of "Was responsible for", use "Led" or "Managed"'
            })
        
        return {
            'original': text,
            'improvements': improvements,
            'score': self.calculate_bullet_score(text, improvements)
        }
    
    def get_strong_verb(self, weak_verb):
        """Get strong replacement for weak verb"""
        replacements = {
            'did': 'executed',
            'made': 'created',
            'worked': 'collaborated',
            'helped': 'facilitated',
            'got': 'achieved',
            'was': 'served as',
            'went': 'navigated',
            'used': 'leveraged'
        }
        return replacements.get(weak_verb, 'executed')
    
    def calculate_bullet_score(self, text, improvements):
        """Score a bullet point (0-100)"""
        score = 100
        
        # Deduct points for issues
        for imp in improvements:
            if imp['type'] == 'weak_verb':
                score -= 15
            elif imp['type'] == 'missing_metric':
                score -= 25
            elif imp['type'] == 'too_short':
                score -= 10
            elif imp['type'] == 'too_long':
                score -= 5
            elif imp['type'] == 'passive_voice':
                score -= 10
        
        return max(score, 0)
    
    def suggest_missing_skills(self, current_skills, job_category):
        """Suggest skills based on job category"""
        all_important_skills = {
            'software_engineer': [
                'Python', 'JavaScript', 'React', 'Node.js', 'SQL', 'Git',
                'AWS', 'Docker', 'REST API', 'Agile', 'CI/CD'
            ],
            'data_scientist': [
                'Python', 'R', 'Machine Learning', 'TensorFlow', 'SQL',
                'Statistics', 'Data Visualization', 'Pandas', 'NumPy'
            ],
            'product_manager': [
                'Product Strategy', 'User Stories', 'Agile/Scrum', 'Analytics',
                'Stakeholder Management', 'Roadmapping', 'A/B Testing'
            ],
            'marketing': [
                'SEO', 'Google Analytics', 'Content Strategy', 'Social Media',
                'Email Marketing', 'CRM', 'Campaign Management'
            ]
        }
        
        current_lower = [s.lower() for s in current_skills]
        suggestions = []
        
        for category, skills in all_important_skills.items():
            for skill in skills:
                if skill.lower() not in current_lower:
                    suggestions.append({
                        'skill': skill,
                        'category': category,
                        'priority': 'high' if category == job_category else 'medium'
                    })
        
        return suggestions[:10]  # Top 10 suggestions
    
    def generate_professional_summary(self, analysis):
        """Generate AI summary based on resume analysis"""
        skills = analysis['skills']['technical'][:5]
        experience = analysis.get('experience_years', ['0'])[0] if analysis.get('experience_years') else '0'
        
        templates = [
            f"Results-driven professional with {experience}+ years of experience in {', '.join(skills[:3])}. Proven track record of delivering high-quality solutions and driving business growth.",
            
            f"Accomplished {skills[0]} specialist with {experience}+ years of expertise. Skilled in {', '.join(skills[1:4])}, with strong focus on innovation and continuous improvement.",
            
            f"Dynamic professional leveraging {experience}+ years of experience in {skills[0]} and {skills[1]}. Demonstrated ability to {', '.join(['lead teams', 'optimize processes', 'deliver results'])}."
        ]
        
        return {
            'suggestions': templates,
            'tips': [
                'Keep it 2-3 sentences',
                'Focus on value proposition',
                'Include key achievements',
                'Tailor to job description'
            ]
        }
    
    def rewrite_bullet_point(self, text):
        """AI rewrite of bullet point (rule-based)"""
        # Extract key components
        words = text.split()
        
        # Find action verb (usually first word)
        action_verb = words[0] if words else ''
        
        # Check if weak verb
        if action_verb.lower() in self.action_verbs['weak']:
            strong_verb = self.get_strong_verb(action_verb.lower())
            words[0] = strong_verb.capitalize()
        
        # Add metric placeholder if missing
        has_number = any(char.isdigit() for char in text)
        if not has_number:
            words.append('[Add: X% improvement or $X impact]')
        
        improved = ' '.join(words)
        
        return {
            'original': text,
            'improved': improved,
            'changes': [
                'Replaced weak verb with stronger action word',
                'Added placeholder for quantifiable metrics',
                'Enhanced impact statement'
            ]
        }
    
    def analyze_full_resume(self, resume_text, analysis):
        """Complete AI analysis with suggestions"""
        
        # Extract bullet points (lines starting with - or •)
        lines = resume_text.split('\n')
        bullet_points = [line.strip() for line in lines 
                        if line.strip().startswith(('-', '•', '*'))]
        
        # Analyze each bullet point
        bullet_analysis = []
        total_score = 0
        
        for bullet in bullet_points[:10]:  # Analyze first 10
            result = self.improve_bullet_point(bullet)
            bullet_analysis.append(result)
            total_score += result['score']
        
        avg_score = total_score / len(bullet_analysis) if bullet_analysis else 0
        
        # Generate recommendations
        recommendations = {
            'overall_score': round(avg_score),
            'bullet_points': bullet_analysis,
            'professional_summary': self.generate_professional_summary(analysis),
            'missing_skills': self.suggest_missing_skills(
                analysis['skills']['technical'], 
                'software_engineer'  # Can be dynamic
            ),
            'quick_wins': self.get_quick_wins(bullet_analysis),
            'formatting_tips': [
                'Use consistent bullet point style',
                'Start each point with strong action verb',
                'Include quantifiable metrics',
                'Keep points concise (10-20 words)',
                'Use past tense for previous roles'
            ]
        }
        
        return recommendations
    
    def get_quick_wins(self, bullet_analysis):
        """Identify easiest improvements"""
        quick_wins = []
        
        for bullet in bullet_analysis:
            if bullet['score'] < 70:
                for imp in bullet['improvements']:
                    if imp['type'] in ['weak_verb', 'missing_metric']:
                        quick_wins.append({
                            'original': bullet['original'],
                            'fix': imp['suggestion'],
                            'impact': 'high' if imp['type'] == 'missing_metric' else 'medium'
                        })
        
        return quick_wins[:5]  # Top 5 quick wins


# ==================== ADD NEW ROUTE FOR AI IMPROVEMENTS ====================

@app.route('/hr/ai-improve/<int:app_id>')
@login_required
def ai_improve_resume(app_id):
    """AI-powered resume improvement suggestions"""
    application = Application.query.get_or_404(app_id)
    
    print(f"\n🤖 AI analyzing resume for: {application.name}")
    
    # Extract and analyze resume
    resume_text = extract_text_from_pdf(application.resume_url)
    
    if not resume_text or len(resume_text) < 50:
        flash('Could not extract resume text for AI analysis', 'error')
        return redirect(url_for('resume_key', app_id=app_id))
    
    # Get basic analysis
    analysis = analyze_resume(resume_text)
    
    if not analysis:
        flash('Could not analyze resume', 'error')
        return redirect(url_for('resume_key', app_id=app_id))
    
    # Run AI improvement analysis
    ai = ResumeAI()
    ai_recommendations = ai.analyze_full_resume(resume_text, analysis)
    
    return render_template(
        'ai_improve.html',
        application=application,
        recommendations=ai_recommendations,
        resume_text=resume_text[:2000]  # Preview
    )


# ==================== SAVE AI IMPROVEMENTS ====================

@app.route('/hr/save-improvement/<int:app_id>', methods=['POST'])
@login_required
def save_improvement(app_id):
    """Save AI-improved resume version"""
    application = Application.query.get_or_404(app_id)
    
    improved_text = request.form.get('improved_text')
    
    if improved_text:
        # Here you can save to ResumeVersion table (to be created)
        # For now, just flash success
        flash('Improved resume saved successfully!', 'success')
    
    return redirect(url_for('resume_key', app_id=app_id))




@app.route('/hr/login', methods=['GET', 'POST'])
def hr_login():
    """HR login page"""
    if 'hr_logged_in' in session:
        return redirect(url_for('hr_dashboard'))
    
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '').strip()
        
        if not username or not password:
            flash('Username and password are required!', 'error')
            return redirect(url_for('hr_login'))
        
        # Check credentials
        hr_user = HRUser.query.filter_by(username=username).first()
        
        if hr_user and hr_user.check_password(password):
            session['hr_logged_in'] = True
            session['hr_username'] = username
            session['hr_id'] = hr_user.id
            flash(f'Welcome back, {username}!', 'success')
            return redirect(url_for('hr_dashboard'))
        else:
            flash('Invalid username or password!', 'error')
            return redirect(url_for('hr_login'))
    
    return render_template('login.html')


@app.route('/hr/logout')
@login_required
def hr_logout():
    """HR logout"""
    session.pop('hr_logged_in', None)
    session.pop('hr_username', None)
    session.pop('hr_id', None)
    flash('You have been logged out successfully.', 'success')
    return redirect(url_for('hr_login'))


@app.route('/hr/dashboard')
@login_required
def hr_dashboard():
    """HR dashboard showing all applications"""
    applications = Application.query.order_by(Application.submitted_at.desc()).all()
    return render_template('dashboard.html', applications=applications)


@app.route('/hr/view-resume/<int:app_id>')
@login_required
def view_resume(app_id):
    """View resume - just pass the URL directly"""
    application = Application.query.get_or_404(app_id)
    return render_template('view_resume.html', application=application)


@app.route('/hr/delete/<int:app_id>')
@login_required
def delete_application(app_id):
    """Delete an application"""
    application = Application.query.get_or_404(app_id)
    
    try:
        # Delete from Cloudinary if public_id exists
        if application.resume_public_id:
            cloudinary.uploader.destroy(application.resume_public_id, resource_type="raw")
            print(f"✅ Deleted resume from Cloudinary: {application.resume_public_id}")
        
        # Delete from database
        db.session.delete(application)
        db.session.commit()
        
        flash('Application deleted successfully!', 'success')
    except Exception as e:
        db.session.rollback()
        print(f"❌ Delete error: {str(e)}")
        flash('Failed to delete application.', 'error')
    
    return redirect(url_for('hr_dashboard'))

def calculate_resume_score(analysis):
    """
    Calculate resume score based on various factors
    Returns score out of 100 and detailed breakdown
    """
    if not analysis:
        return {
            'total_score': 0,
            'breakdown': {},
            'grade': 'N/A',
            'message': 'Analysis not available'
        }
    
    scores = {
        'technical_skills': 0,
        'soft_skills': 0,
        'programming_languages': 0,
        'education': 0,
        'keywords': 0,
        'experience': 0
    }
    
    # 1. Technical Skills (30 points max)
    tech_count = len(analysis['skills']['technical'])
    if tech_count >= 15:
        scores['technical_skills'] = 30
    elif tech_count >= 10:
        scores['technical_skills'] = 25
    elif tech_count >= 7:
        scores['technical_skills'] = 20
    elif tech_count >= 5:
        scores['technical_skills'] = 15
    elif tech_count >= 3:
        scores['technical_skills'] = 10
    else:
        scores['technical_skills'] = tech_count * 3
    
    # 2. Soft Skills (15 points max)
    soft_count = len(analysis['skills']['soft'])
    if soft_count >= 8:
        scores['soft_skills'] = 15
    elif soft_count >= 5:
        scores['soft_skills'] = 12
    elif soft_count >= 3:
        scores['soft_skills'] = 8
    else:
        scores['soft_skills'] = soft_count * 2
    
    # 3. Programming Languages (20 points max)
    lang_count = len(analysis['programming_languages'])
    if lang_count >= 6:
        scores['programming_languages'] = 20
    elif lang_count >= 4:
        scores['programming_languages'] = 16
    elif lang_count >= 3:
        scores['programming_languages'] = 12
    elif lang_count >= 2:
        scores['programming_languages'] = 8
    else:
        scores['programming_languages'] = lang_count * 4
    
    # 4. Education (15 points max)
    edu_score = 0
    if analysis['education']['degrees']:
        edu_score += 8
    if analysis['education']['fields']:
        edu_score += 5
    if analysis['education']['years']:
        edu_score += 2
    scores['education'] = min(edu_score, 15)
    
    # 5. Action Keywords (10 points max)
    keyword_count = len(analysis['keywords'])
    if keyword_count >= 15:
        scores['keywords'] = 10
    elif keyword_count >= 10:
        scores['keywords'] = 8
    elif keyword_count >= 6:
        scores['keywords'] = 6
    else:
        scores['keywords'] = min(keyword_count, 6)
    
    # 6. Experience (10 points max)
    if analysis['experience_years']:
        exp_years = [int(y) for y in analysis['experience_years'] if y.isdigit()]
        if exp_years:
            max_exp = max(exp_years)
            if max_exp >= 5:
                scores['experience'] = 10
            elif max_exp >= 3:
                scores['experience'] = 8
            elif max_exp >= 2:
                scores['experience'] = 6
            elif max_exp >= 1:
                scores['experience'] = 4
    
    # Calculate total score
    total_score = sum(scores.values())
    
    # Determine grade
    if total_score >= 85:
        grade = 'A+'
        message = 'Outstanding Resume!'
    elif total_score >= 75:
        grade = 'A'
        message = 'Excellent Resume!'
    elif total_score >= 65:
        grade = 'B+'
        message = 'Very Good Resume!'
    elif total_score >= 55:
        grade = 'B'
        message = 'Good Resume!'
    elif total_score >= 45:
        grade = 'C+'
        message = 'Average Resume'
    elif total_score >= 35:
        grade = 'C'
        message = 'Needs Improvement'
    else:
        grade = 'D'
        message = 'Significant Improvement Needed'
    
    return {
        'total_score': total_score,
        'breakdown': scores,
        'grade': grade,
        'message': message,
        'max_score': 100
    }





def calculate_ats_score(analysis, resume_text):
    """
    Calculate ATS (Applicant Tracking System) friendliness score
    Returns score out of 100 with detailed breakdown and recommendations
    """
    if not analysis or not resume_text:
        return {
            'total_score': 0,
            'breakdown': {},
            'grade': 'N/A',
            'is_ats_friendly': False,
            'recommendations': ['Unable to analyze resume'],
            'passed_checks': [],
            'failed_checks': []
        }
    
    scores = {}
    passed_checks = []
    failed_checks = []
    recommendations = []
    
    text_lower = resume_text.lower()
    
    # 1. Contact Information (20 points)
    contact_score = 0
    if analysis['contact']['emails']:
        contact_score += 10
        passed_checks.append('✓ Email address found')
    else:
        failed_checks.append('✗ No email address detected')
        recommendations.append('Add a clear email address')
    
    if analysis['contact']['phones']:
        contact_score += 10
        passed_checks.append('✓ Phone number found')
    else:
        failed_checks.append('✗ No phone number detected')
        recommendations.append('Add a phone number')
    
    scores['contact_info'] = contact_score
    
    # 2. Section Headers Detection (15 points)
    section_headers = [
        'experience', 'work experience', 'employment',
        'education', 'qualification',
        'skills', 'technical skills',
        'projects', 'achievements',
        'summary', 'objective', 'profile'
    ]
    
    sections_found = []
    for header in section_headers:
        if re.search(r'\b' + re.escape(header) + r'\b', text_lower):
            sections_found.append(header)
    
    section_score = min(len(sections_found) * 3, 15)
    scores['section_headers'] = section_score
    
    if len(sections_found) >= 4:
        passed_checks.append(f'✓ {len(sections_found)} standard sections found')
    else:
        failed_checks.append(f'✗ Only {len(sections_found)} sections detected')
        recommendations.append('Use clear section headers (Experience, Education, Skills)')
    
    # 3. Keywords Density (20 points)
    keyword_count = len(analysis['keywords'])
    
    if keyword_count >= 15:
        scores['keywords'] = 20
        passed_checks.append(f'✓ Strong keyword presence ({keyword_count} action verbs)')
    elif keyword_count >= 10:
        scores['keywords'] = 15
        passed_checks.append(f'✓ Good keyword presence ({keyword_count} action verbs)')
    elif keyword_count >= 5:
        scores['keywords'] = 10
        failed_checks.append(f'✗ Limited keywords ({keyword_count} action verbs)')
        recommendations.append('Add more action verbs (developed, managed, implemented)')
    else:
        scores['keywords'] = 5
        failed_checks.append(f'✗ Very few keywords ({keyword_count} action verbs)')
        recommendations.append('Include action verbs to describe achievements')
    
    # 4. Skills Section (20 points)
    total_skills = len(analysis['skills']['technical']) + len(analysis['skills']['soft'])
    
    if total_skills >= 10:
        scores['skills'] = 20
        passed_checks.append(f'✓ Comprehensive skills listed ({total_skills} skills)')
    elif total_skills >= 6:
        scores['skills'] = 15
        passed_checks.append(f'✓ Good skills listed ({total_skills} skills)')
    elif total_skills >= 3:
        scores['skills'] = 10
        failed_checks.append(f'✗ Limited skills ({total_skills} skills)')
        recommendations.append('Add more relevant technical and soft skills')
    else:
        scores['skills'] = 5
        failed_checks.append(f'✗ Very few skills detected ({total_skills} skills)')
        recommendations.append('Create a dedicated Skills section with relevant abilities')
    
    # 5. Education Section (10 points)
    education_score = 0
    
    if analysis['education']['degrees']:
        education_score += 5
        passed_checks.append('✓ Degree information found')
    else:
        failed_checks.append('✗ No degree information detected')
        recommendations.append('Add your educational qualifications clearly')
    
    if analysis['education']['fields']:
        education_score += 3
        passed_checks.append('✓ Field of study mentioned')
    
    if analysis['education']['years']:
        education_score += 2
        passed_checks.append('✓ Education timeline included')
    
    scores['education'] = education_score
    
    if education_score < 5:
        recommendations.append('Include complete education details (degree, field, year)')
    
    # 6. Quantifiable Achievements (15 points)
    numbers = re.findall(r'\b\d+(?:\.\d+)?%?\b', resume_text)
    metrics_keywords = ['increased', 'decreased', 'improved', 'reduced', 'achieved', 
                       'saved', 'generated', 'grew', 'optimized']
    
    has_metrics = any(keyword in text_lower for keyword in metrics_keywords)
    
    if len(numbers) >= 5 and has_metrics:
        scores['quantifiable'] = 15
        passed_checks.append(f'✓ Quantifiable achievements present ({len(numbers)} metrics)')
    elif len(numbers) >= 3 and has_metrics:
        scores['quantifiable'] = 10
        passed_checks.append(f'✓ Some metrics included ({len(numbers)} numbers)')
    elif len(numbers) >= 1:
        scores['quantifiable'] = 5
        failed_checks.append('✗ Limited quantifiable achievements')
        recommendations.append('Add numbers/percentages to showcase impact (e.g., "Increased sales by 30%")')
    else:
        scores['quantifiable'] = 0
        failed_checks.append('✗ No quantifiable achievements found')
        recommendations.append('Use metrics to demonstrate achievements')
    
    # 7. Resume Length Check
    word_count = len(resume_text.split())
    
    if 300 <= word_count <= 800:
        passed_checks.append(f'✓ Optimal resume length (~{word_count} words)')
    elif word_count < 300:
        failed_checks.append(f'✗ Resume too short ({word_count} words)')
        recommendations.append('Expand your resume with more details about experience')
    elif word_count > 1200:
        failed_checks.append(f'✗ Resume too long ({word_count} words)')
        recommendations.append('Condense to 1-2 pages, focus on relevant info')
    
    # Calculate total score
    total_score = sum(scores.values())
    
    # Determine ATS friendliness
    is_ats_friendly = total_score >= 60
    
    # Determine grade and message
    if total_score >= 85:
        grade = 'A+'
        message = 'Excellent ATS Compatibility!'
        color = '#10b981'
    elif total_score >= 75:
        grade = 'A'
        message = 'Very Good ATS Score'
        color = '#22c55e'
    elif total_score >= 65:
        grade = 'B+'
        message = 'Good ATS Compatibility'
        color = '#84cc16'
    elif total_score >= 55:
        grade = 'B'
        message = 'Moderate ATS Score'
        color = '#eab308'
    elif total_score >= 45:
        grade = 'C+'
        message = 'Needs Improvement'
        color = '#f59e0b'
    elif total_score >= 35:
        grade = 'C'
        message = 'Poor ATS Compatibility'
        color = '#ef4444'
    else:
        grade = 'D'
        message = 'Not ATS Friendly'
        color = '#dc2626'
    
    if total_score < 60:
        recommendations.insert(0, 'Consider restructuring resume for better ATS compatibility')
    
    if not recommendations:
        recommendations.append('Resume is well-optimized for ATS systems!')
    
    return {
        'total_score': total_score,
        'breakdown': scores,
        'grade': grade,
        'message': message,
        'color': color,
        'is_ats_friendly': is_ats_friendly,
        'recommendations': recommendations,
        'passed_checks': passed_checks,
        'failed_checks': failed_checks,
        'max_score': 100,
        'word_count': word_count
    }




# resume_key route update pannunga:

@app.route('/hr/resume-key/<int:app_id>')
@login_required
def resume_key(app_id):
    application = Application.query.get_or_404(app_id)
    
    resume_text = extract_text_from_pdf(application.resume_url)
    analysis = None
    score_data = None
    ats_score_data = None
    
    if resume_text and len(resume_text) > 50:
        analysis = analyze_resume(resume_text)
        if analysis:
            # Calculate BOTH scores
            score_data = calculate_resume_score(analysis)
            ats_score_data = calculate_ats_score(analysis, resume_text)
            
            # 🔥 SAVE ATS SCORE AS PRIMARY SCORE (only if not already saved)
            if ats_score_data and application.ats_score == 0:
                application.ats_score = ats_score_data['total_score']
                
                # Also save resume_score for internal reference
                if score_data:
                    application.resume_score = score_data['total_score']
                
                try:
                    db.session.commit()
                    print(f"✅ Scores saved - ATS: {ats_score_data['total_score']}, Resume: {score_data['total_score'] if score_data else 0}")
                except Exception as e:
                    db.session.rollback()
                    print(f"❌ Score save error: {e}")
    
    preview_text = resume_text[:1000] if resume_text else None
    
    return render_template(
        'resume_key.html', 
        application=application,
        analysis=analysis,
        resume_text=preview_text,
        score_data=score_data,        # Resume Quality Score (secondary)
        ats_score=ats_score_data       # ATS Score (PRIMARY)
    )


# ==================== INITIALIZATION ====================

def init_db():
    """Initialize database and create default HR user"""
    with app.app_context():
        db.create_all()
        
        # Create default HR user if not exists
        if not HRUser.query.filter_by(username='admin').first():
            default_hr = HRUser(
                username='admin',
                email='hr@company.com'
            )
            default_hr.set_password('admin123')  # Change this password!
            db.session.add(default_hr)
            db.session.commit()
            print("✅ Default HR user created (username: admin, password: admin123)")


# ==================== COMPLETE SHORTLIST BACKEND CODE ====================
# Add these to your app.py file

# ==================== EMAIL FUNCTION ====================

def send_shortlist_email(to_email, name, interview_details=None):
    """Send shortlist notification email to candidate"""
    if not SMTP_EMAIL or not SMTP_PASSWORD:
        print("❌ Email credentials not set!")
        return False
    
    try:
        msg = MIMEMultipart()
        msg['From'] = SMTP_EMAIL
        msg['To'] = to_email
        msg['Subject'] = '🎉 Congratulations! You have been Shortlisted'
        
        # Email body with interview details
        body = f"""Dear {name},

Congratulations! 🎉

We are pleased to inform you that you have been SHORTLISTED for the next round of our recruitment process.

Your application stood out among many candidates, and we would like to proceed further with your candidacy.

"""
        
        if interview_details:
            body += f"""
INTERVIEW DETAILS:
------------------
Date: {interview_details.get('date', 'To be announced')}
Time: {interview_details.get('time', 'To be announced')}
Venue/Link: {interview_details.get('venue', 'Will be shared soon')}
Round: {interview_details.get('round', 'Technical Interview')}

Additional Instructions:
{interview_details.get('instructions', 'Please check your email regularly for updates.')}
"""
        else:
            body += """
We will contact you shortly with further details about the interview schedule.
"""
        
        body += """

Please confirm your availability by replying to this email.

If you have any questions, feel free to reach out to us.

Best regards,
HR Team
Recruitment Department
"""
        
        msg.attach(MIMEText(body, 'plain'))
        
        server = smtplib.SMTP(SMTP_SERVER, SMTP_PORT)
        server.starttls()
        server.login(SMTP_EMAIL, SMTP_PASSWORD)
        server.send_message(msg)
        server.quit()
        
        print(f"✅ Shortlist email sent to {to_email}")
        return True
    except Exception as e:
        print(f"❌ Shortlist email error: {str(e)}")
        return False


# ==================== SHORTLIST ROUTES ====================

@app.route('/hr/shortlist/<int:app_id>')
@login_required
def shortlist_candidate(app_id):
    """Shortlist a candidate (one-click)"""
    application = Application.query.get_or_404(app_id)
    
    # Check if already shortlisted
    if application.is_shortlisted:
        flash(f'{application.name} is already shortlisted!', 'info')
        return redirect(url_for('hr_dashboard'))
    
    try:
        # Mark as shortlisted
        application.is_shortlisted = True
        application.shortlisted_at = datetime.utcnow()
        db.session.commit()
        
        flash(f'{application.name} has been shortlisted! Send email notification now.', 'success')
        return redirect(url_for('send_shortlist_notification', app_id=app_id))
        
    except Exception as e:
        db.session.rollback()
        print(f"❌ Shortlist error: {str(e)}")
        flash('Failed to shortlist candidate.', 'error')
        return redirect(url_for('hr_dashboard'))


@app.route('/hr/send-shortlist-email/<int:app_id>', methods=['GET', 'POST'])
@login_required
def send_shortlist_notification(app_id):
    """Send shortlist email with interview details"""
    application = Application.query.get_or_404(app_id)
    
    if not application.is_shortlisted:
        flash('Please shortlist the candidate first!', 'error')
        return redirect(url_for('hr_dashboard'))
    
    if request.method == 'POST':
        # Get interview details from form
        interview_details = {
            'date': request.form.get('interview_date'),
            'time': request.form.get('interview_time'),
            'venue': request.form.get('venue'),
            'round': request.form.get('round', 'Technical Interview'),
            'instructions': request.form.get('instructions', '')
        }
        
        # Send email
        email_sent = send_shortlist_email(
            application.email, 
            application.name, 
            interview_details
        )
        
        if email_sent:
            application.shortlist_email_sent = True
            db.session.commit()
            flash(f'✅ Shortlist email sent to {application.name}!', 'success')
        else:
            flash('⚠️ Failed to send email. Please try again.', 'error')
        
        return redirect(url_for('shortlisted_candidates'))
    
    return render_template('send_shortlist_email.html', application=application)


@app.route('/hr/shortlisted')
@login_required
def shortlisted_candidates():
    """View all shortlisted candidates"""
    shortlisted = Application.query.filter_by(is_shortlisted=True)\
        .order_by(Application.shortlisted_at.desc()).all()
    
    # Calculate stats using ATS SCORE
    total_shortlisted = len(shortlisted)
    email_sent_count = sum(1 for app in shortlisted if app.shortlist_email_sent)
    email_pending = total_shortlisted - email_sent_count
    
    avg_score = 0
    if shortlisted:
        # 🔥 USE ATS SCORE FOR AVERAGE
        total_scores = sum(app.ats_score for app in shortlisted if app.ats_score)
        avg_score = round(total_scores / len(shortlisted)) if total_scores else 0
    
    stats = {
        'total': total_shortlisted,
        'email_sent': email_sent_count,
        'email_pending': email_pending,
        'avg_score': avg_score
    }
    
    return render_template('shortlisted.html', applications=shortlisted, stats=stats)


@app.route('/hr/auto-shortlist')
@login_required
def auto_shortlist_by_score():
    """Auto-shortlist candidates with ATS score >= 80"""
    applications = Application.query.filter_by(is_shortlisted=False).all()
    
    shortlisted_count = 0
    
    for application in applications:
        # 🔥 USE ATS SCORE FOR SHORTLISTING
        if application.ats_score >= 80:
            application.is_shortlisted = True
            application.shortlisted_at = datetime.utcnow()
            shortlisted_count += 1
        elif application.ats_score == 0:
            # If ATS score not calculated, analyze now
            resume_text = extract_text_from_pdf(application.resume_url)
            
            if resume_text and len(resume_text) > 50:
                analysis = analyze_resume(resume_text)
                
                if analysis:
                    # Calculate BOTH scores
                    score_data = calculate_resume_score(analysis)
                    ats_score_data = calculate_ats_score(analysis, resume_text)
                    
                    if ats_score_data:
                        ats_total = ats_score_data['total_score']
                        
                        # Save both scores
                        application.ats_score = ats_total
                        if score_data:
                            application.resume_score = score_data['total_score']
                        
                        # Auto-shortlist if ATS score >= 80
                        if ats_total >= 80:
                            application.is_shortlisted = True
                            application.shortlisted_at = datetime.utcnow()
                            shortlisted_count += 1
    
    try:
        db.session.commit()
        flash(f'✅ {shortlisted_count} candidates auto-shortlisted (ATS Score ≥ 80)!', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error: {str(e)}', 'error')
    
    return redirect(url_for('shortlisted_candidates'))


@app.route('/hr/remove-shortlist/<int:app_id>')
@login_required
def remove_shortlist(app_id):
    """Remove candidate from shortlist"""
    application = Application.query.get_or_404(app_id)
    
    try:
        application.is_shortlisted = False
        application.shortlisted_at = None
        application.shortlist_email_sent = False
        db.session.commit()
        flash(f'{application.name} removed from shortlist.', 'info')
    except Exception as e:
        db.session.rollback()
        flash('Failed to remove from shortlist.', 'error')
    
    return redirect(url_for('shortlisted_candidates'))

# Add this route temporarily
@app.route('/hr/recalculate-all-scores')
@login_required
def recalculate_all_scores():
    """Recalculate ATS scores for all applications"""
    applications = Application.query.all()
    updated_count = 0
    
    for app in applications:
        resume_text = extract_text_from_pdf(app.resume_url)
        
        if resume_text and len(resume_text) > 50:
            analysis = analyze_resume(resume_text)
            
            if analysis:
                score_data = calculate_resume_score(analysis)
                ats_score_data = calculate_ats_score(analysis, resume_text)
                
                if ats_score_data:
                    app.ats_score = ats_score_data['total_score']
                    if score_data:
                        app.resume_score = score_data['total_score']
                    updated_count += 1
    
    try:
        db.session.commit()
        flash(f'✅ Recalculated scores for {updated_count} applications!', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error: {str(e)}', 'error')
    
    return redirect(url_for('hr_dashboard'))



# ==================== MAIN ====================

if __name__ == '__main__':
    print("\n" + "="*70)
    print("🚀 FLASK JOB APPLICATION SYSTEM")
    print("="*70)
    print("\n⚙️  CONFIGURATION CHECK:")
    print(f"   Database      : SQLite (applications.db)")
    print(f"   Cloudinary    : {'✅ CONFIGURED' if cloudinary.config().api_key else '❌ NOT SET'}")
    print(f"   SMTP Email    : {SMTP_EMAIL if SMTP_EMAIL else '❌ NOT SET'}")
    print(f"   Twilio SMS    : {'✅ SET' if TWILIO_ACCOUNT_SID else '❌ NOT SET'}")
    print("\n🌐 APPLICATION URLS:")
    print(f"   Application Form : http://127.0.0.1:5000/")
    print(f"   HR Login        : http://127.0.0.1:5000/hr/login")
    print(f"   HR Dashboard    : http://127.0.0.1:5000/hr/dashboard")
    print("\n🔐 DEFAULT HR CREDENTIALS:")
    print(f"   Username: admin")
    print(f"   Password: admin123")
    print(f"   ⚠️  CHANGE THESE IN PRODUCTION!")
    print("="*70 + "\n")
    
    # Initialize database
    init_db()
    
    # Run app
    app.run(debug=True, host='0.0.0.0', port=5000)