-- ○○대학교 AX 데모 스키마 (PostgreSQL)
CREATE TABLE colleges (college_id VARCHAR(4) PRIMARY KEY, name VARCHAR(50) NOT NULL);
CREATE TABLE departments (dept_id VARCHAR(4) PRIMARY KEY, name VARCHAR(50) NOT NULL,
  college_id VARCHAR(4) NOT NULL REFERENCES colleges(college_id));
CREATE TABLE professors (prof_id VARCHAR(4) PRIMARY KEY, name VARCHAR(30) NOT NULL,
  dept_id VARCHAR(4) NOT NULL REFERENCES departments(dept_id), position VARCHAR(20),
  hire_date DATE NOT NULL, retire_date DATE, email VARCHAR(100),
  resident_no VARCHAR(14), phone VARCHAR(13));  -- 가짜 개인정보(마스킹 데모용)
CREATE TABLE students (student_id VARCHAR(10) PRIMARY KEY, name VARCHAR(30) NOT NULL,
  dept_id VARCHAR(4) NOT NULL REFERENCES departments(dept_id),
  advisor_prof_id VARCHAR(4) REFERENCES professors(prof_id),
  admission_year INTEGER NOT NULL, status VARCHAR(10) NOT NULL,
  resident_no VARCHAR(14), phone VARCHAR(13));  -- 가짜 개인정보(마스킹 데모용)
CREATE TABLE courses (course_id VARCHAR(8) PRIMARY KEY, name VARCHAR(50) NOT NULL,
  dept_id VARCHAR(4) NOT NULL REFERENCES departments(dept_id), credits INTEGER NOT NULL,
  prereq_course_id VARCHAR(8) REFERENCES courses(course_id));
CREATE TABLE course_offerings (offering_id VARCHAR(4) PRIMARY KEY,
  course_id VARCHAR(8) NOT NULL REFERENCES courses(course_id),
  prof_id VARCHAR(4) NOT NULL REFERENCES professors(prof_id),
  year INTEGER NOT NULL, semester INTEGER NOT NULL, classroom VARCHAR(30));
CREATE TABLE enrollments (student_id VARCHAR(10) REFERENCES students(student_id),
  offering_id VARCHAR(4) REFERENCES course_offerings(offering_id), grade VARCHAR(2),
  PRIMARY KEY (student_id, offering_id));
CREATE TABLE dormitories (dorm_id VARCHAR(4) PRIMARY KEY, name VARCHAR(30) NOT NULL,
  room_type VARCHAR(10), semester_fee INTEGER NOT NULL);
CREATE TABLE dorm_assignments (student_id VARCHAR(10) REFERENCES students(student_id),
  dorm_id VARCHAR(4) REFERENCES dormitories(dorm_id), room_no VARCHAR(10),
  year INTEGER NOT NULL, semester INTEGER NOT NULL, PRIMARY KEY (student_id, year, semester));
CREATE TABLE tuition_payments (student_id VARCHAR(10) REFERENCES students(student_id),
  year INTEGER NOT NULL, semester INTEGER NOT NULL, tuition INTEGER NOT NULL,
  discount INTEGER NOT NULL, paid_amount INTEGER NOT NULL, paid_at DATE,
  PRIMARY KEY (student_id, year, semester));
CREATE TABLE scholarships (scholarship_id VARCHAR(6) PRIMARY KEY,
  student_id VARCHAR(10) REFERENCES students(student_id), name VARCHAR(50) NOT NULL,
  amount INTEGER NOT NULL, year INTEGER NOT NULL, semester INTEGER NOT NULL);
-- PDF 등록부: 금액·본문은 없고 "누구의 어떤 문서가 어디 있나"만 안다
CREATE TABLE documents (doc_id VARCHAR(8) PRIMARY KEY, doc_type VARCHAR(30) NOT NULL,
  owner_type VARCHAR(20) NOT NULL, owner_id VARCHAR(10) NOT NULL, title VARCHAR(100),
  file_path VARCHAR(200) NOT NULL, issued_at DATE);
