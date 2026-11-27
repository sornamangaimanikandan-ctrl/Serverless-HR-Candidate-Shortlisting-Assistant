# # update_db.py
# from app import app, db

# with app.app_context():
#     print("🔄 Updating database...")
#     db.drop_all()  # Delete old tables
#     db.create_all()  # Create new tables with new columns
#     print("✅ Database updated successfully!")


# update_db.py
from app import app, db
from sqlalchemy import text

print("\n🔧 Starting database migration...")
print("="*50)

with app.app_context():
    try:
        # Modern SQLAlchemy syntax
        with db.engine.connect() as conn:
            conn.execute(text('ALTER TABLE application ADD COLUMN ats_score INTEGER DEFAULT 0'))
            conn.commit()
        
        print("✅ Successfully added 'ats_score' column to Application table!")
        print("="*50)
        
        # Verify the column was added
        from app import Application
        first_app = Application.query.first()
        if first_app:
            print(f"\n📊 Verification:")
            print(f"   Application ID: {first_app.id}")
            print(f"   Name: {first_app.name}")
            print(f"   Resume Score: {first_app.resume_score}")
            print(f"   ATS Score: {first_app.ats_score}")
            print("\n✅ Column verified successfully!")
        else:
            print("\n⚠️  No applications found for verification")
        
    except Exception as e:
        error_msg = str(e)
        
        if 'duplicate column name' in error_msg.lower():
            print("⚠️  Column 'ats_score' already exists!")
            print("✅ No migration needed.")
        else:
            print(f"❌ Migration failed: {error_msg}")
            print("\n💡 Alternative: Recreate the database")
            print("   1. Backup your data")
            print("   2. Delete applications.db")
            print("   3. Run the app again to recreate tables")

print("="*50)
print("✅ Migration script completed!\n")